#include <algorithm>
#include <cstdint>
#include <iterator>
#include <map>
#include <optional>
#include <set>
#include <stdexcept>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using Id = std::int64_t;
using Ids = std::set<Id>;
using Link = std::pair<Id, Id>;
using Minutes = std::int64_t;

class LocationDenied : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

class StaffDenied : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

struct Change {
    std::vector<Id> add;
    std::vector<Id> remove;
};

Change plan_change(const Ids& current, const Ids& requested, const Ids& visible, bool restricted) {
    if (!std::includes(visible.begin(), visible.end(), requested.begin(), requested.end())) {
        throw LocationDenied("Location outside the permitted scope");
    }

    Change result;
    bool shares_location = false;
    for (Id site : current) {
        // A manager can replace only the part of a staff member's assignments they can see.
        if (restricted && !visible.count(site)) {
            continue;
        }
        shares_location = true;
        if (!requested.count(site)) {
            result.remove.push_back(site);
        }
    }
    if (restricted && !shares_location) {
        throw StaffDenied("No shared location with this staff member");
    }
    std::set_difference(requested.begin(), requested.end(), current.begin(), current.end(),
                        std::back_inserter(result.add));
    return result;
}

class LocationIndex {
public:
    explicit LocationIndex(const std::vector<Link>& links) {
        for (const auto& [member, site] : links) {
            by_member_[member].insert(site);
        }
    }

    std::vector<Id> locations_for(Id member) const {
        const auto it = by_member_.find(member);
        if (it == by_member_.end()) {
            return {};
        }
        return {it->second.begin(), it->second.end()};
    }

    std::vector<Id> locations() const {
        Ids sites;
        for (const auto& entry : by_member_) {
            sites.insert(entry.second.begin(), entry.second.end());
        }
        return {sites.begin(), sites.end()};
    }

    // A shared master is visible, but their hours belong to the report only if all sites are included.
    std::pair<Ids, Ids> staff_scope(const Ids& selected) const {
        Ids visible;
        Ids with_hours;
        for (const auto& [member, sites] : by_member_) {
            bool any = false;
            bool all = true;
            for (Id site : sites) {
                if (selected.count(site)) {
                    any = true;
                } else {
                    all = false;
                }
                if (any && !all) {
                    break;
                }
            }
            if (any) {
                visible.insert(member);
            }
            if (all) {
                with_hours.insert(member);
            }
        }
        return {std::move(visible), std::move(with_hours)};
    }

    // There is no per-location split for a master assigned to multiple locations.
    std::map<Id, std::map<Id, Minutes>> minutes_by_location(
        const std::map<Id, std::optional<Minutes>>& hours
    ) const {
        std::map<Id, std::map<Id, Minutes>> result;
        for (const auto& [staff, minutes] : hours) {
            if (!minutes || !*minutes) {
                continue;
            }
            const auto it = by_member_.find(staff);
            if (it != by_member_.end() && it->second.size() == 1) {
                result[*it->second.begin()][staff] = *minutes;
            }
        }
        return result;
    }

private:
    std::map<Id, Ids> by_member_;
};

}  // namespace

PYBIND11_MODULE(_assignments, module) {
    namespace py = pybind11;
    py::register_exception<LocationDenied>(module, "LocationDenied");
    py::register_exception<StaffDenied>(module, "StaffDenied");
    py::class_<Change>(module, "Change")
        .def_readonly("add", &Change::add)
        .def_readonly("remove", &Change::remove);
    module.def("plan_change", &plan_change, py::arg("current"), py::arg("requested"), py::arg("visible"),
               py::kw_only(), py::arg("restricted"), py::call_guard<py::gil_scoped_release>());

    py::class_<LocationIndex>(module, "LocationIndex")
        .def(py::init<const std::vector<Link>&>())
        .def("locations_for", &LocationIndex::locations_for)
        .def("locations", &LocationIndex::locations, py::call_guard<py::gil_scoped_release>())
        .def("staff_scope", &LocationIndex::staff_scope, py::call_guard<py::gil_scoped_release>())
        .def("minutes_by_location", &LocationIndex::minutes_by_location, py::call_guard<py::gil_scoped_release>());
}
