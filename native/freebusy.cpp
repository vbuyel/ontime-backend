#include <cstddef>
#include <cstdint>
#include <string>
#include <tuple>
#include <unordered_set>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using StaffId = std::int64_t;
using Member = std::tuple<StaffId, std::string, std::string>;
using CalendarIds = std::vector<std::string>;
using Batches = std::vector<CalendarIds>;
using Known = std::unordered_set<std::string>;

// Google Calendar freeBusy.calendarExpansionMax counts calendars, not staff.
constexpr std::size_t batch_size = 50;

Batches partition_ids(const CalendarIds& ids, const Known& cached) {
    Batches result;
    for (const auto& id : ids) {
        if (cached.count(id)) {
            continue;
        }
        if (result.empty() || result.back().size() == batch_size) {
            result.emplace_back();
        }
        result.back().push_back(id);
    }
    return result;
}

// Each plan belongs to one organization and is executed under one Google account.
class FreeBusyPlan {
public:
    explicit FreeBusyPlan(std::vector<Member> members) : members_(std::move(members)) {}

    CalendarIds calendars() const {
        CalendarIds ids;
        Known seen;
        for (const auto& [staff, hours, records] : members_) {
            append(ids, seen, hours);
            append(ids, seen, records);
        }
        return ids;
    }

    Batches missing(const Known& cached) const {
        return partition_ids(calendars(), cached);
    }

    // Bookings need actual event IDs for conflict checks. Only hours use freeBusy here.
    Batches hours(const std::unordered_set<StaffId>& native_shifts) const {
        CalendarIds ids;
        Known seen;
        for (const auto& [staff, hours, records] : members_) {
            if (!native_shifts.count(staff)) {
                append(ids, seen, hours);
            }
        }
        return partition_ids(ids, {});
    }

    std::vector<Member> complete(const Known& available) const {
        std::vector<Member> ready;
        for (const auto& member : members_) {
            const auto& [staff, hours, records] = member;
            if (available.count(hours) && available.count(records)) {
                ready.push_back(member);
            }
        }
        return ready;
    }

private:
    static void append(CalendarIds& ids, Known& seen, const std::string& id) {
        if (seen.insert(id).second) {
            ids.push_back(id);
        }
    }

    std::vector<Member> members_;
};

}  // namespace

PYBIND11_MODULE(_freebusy, module) {
    namespace py = pybind11;
    py::class_<FreeBusyPlan>(module, "FreeBusyPlan")
        .def(py::init<std::vector<Member>>())
        .def_property_readonly("calendars", &FreeBusyPlan::calendars)
        .def("missing", &FreeBusyPlan::missing, py::call_guard<py::gil_scoped_release>())
        .def("hours", &FreeBusyPlan::hours, py::call_guard<py::gil_scoped_release>())
        .def("complete", &FreeBusyPlan::complete, py::call_guard<py::gil_scoped_release>());
}
