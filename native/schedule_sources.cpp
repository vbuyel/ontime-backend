#include <cstddef>
#include <cstdint>
#include <optional>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using Id = std::int64_t;
using Ids = std::unordered_set<Id>;
using Assignment = std::tuple<Id, std::optional<Id>, bool>;
using Shift = std::tuple<Id, Id, bool>;

class ScheduleSources {
public:
    explicit ScheduleSources(const std::vector<Assignment>& assignments) {
        for (const auto& [staff, location, has_shifts] : assignments) {
            auto& sites = locations_[staff];
            if (location) {
                sites.insert(*location);
            }
            // Even a shift outside the requested day switches off Google working hours.
            if (has_shifts) {
                native_.insert(staff);
            }
        }
    }

    const Ids& native_staff() const { return native_; }

    std::vector<std::size_t> working_shifts(const std::vector<Shift>& shifts) const {
        std::vector<std::size_t> selected;
        for (std::size_t i = 0; i < shifts.size(); ++i) {
            const auto& [staff, location, is_shift] = shifts[i];
            const auto member = locations_.find(staff);
            if (is_shift && member != locations_.end() && member->second.count(location)) {
                selected.push_back(i);
            }
        }
        return selected;
    }

    // Google hours carry no site. Infer it only for an unambiguous assignment.
    std::vector<std::pair<Id, std::optional<Id>>> google_locations(const std::vector<Id>& staff) const {
        std::vector<std::pair<Id, std::optional<Id>>> result;
        for (Id id : staff) {
            const auto member = locations_.find(id);
            if (native_.count(id) || member == locations_.end()) {
                continue;
            }
            const auto& sites = member->second;
            result.emplace_back(id, sites.size() == 1 ? std::optional<Id>(*sites.begin()) : std::nullopt);
        }
        return result;
    }

private:
    std::unordered_map<Id, Ids> locations_;
    Ids native_;
};

using Account = std::tuple<Id, std::optional<Id>, bool, std::optional<Id>>;
using Scope = std::pair<std::optional<Id>, std::optional<Ids>>;

// An empty set blocks no location. A missing set applies without a location restriction.
std::unordered_map<Id, Scope> personal_scopes(const Ids& selected, const std::vector<Account>& accounts) {
    std::unordered_map<Id, Scope> scopes;
    for (const auto& [user, staff, manager, site] : accounts) {
        if (staff && !selected.count(*staff)) {
            continue;
        }
        auto& [member, locations] = scopes[user];
        member = staff;
        // A linked staff calendar follows that person across sites, even for a manager.
        if (manager && !staff) {
            if (!locations) {
                locations.emplace();
            }
            if (site) {
                locations->insert(*site);
            }
        }
    }
    return scopes;
}

}  // namespace

PYBIND11_MODULE(_schedule_sources, module) {
    namespace py = pybind11;
    using Release = py::call_guard<py::gil_scoped_release>;
    py::class_<ScheduleSources>(module, "ScheduleSources")
        .def(py::init<const std::vector<Assignment>&>())
        .def_property_readonly("native_staff", &ScheduleSources::native_staff)
        .def("working_shifts", &ScheduleSources::working_shifts, Release())
        .def("google_locations", &ScheduleSources::google_locations, Release());
    module.def("personal_scopes", &personal_scopes, Release());
}
