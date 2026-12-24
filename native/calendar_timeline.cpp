#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <tuple>
#include <unordered_set>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using Id = std::int64_t;
using Tick = std::int64_t;
using Location = std::optional<Id>;
using Locations = std::unordered_set<Id>;
using Types = std::optional<std::unordered_set<std::string>>;
using LocatedEvent = std::tuple<Location, Tick, std::string>;
using Meeting = std::tuple<Tick, Id, Id, std::vector<Id>>;
using Busy = std::tuple<Tick, std::string, std::optional<std::vector<Id>>>;
using Reference = std::pair<std::string, std::size_t>;

struct Timeline {
    // Summary inputs retain their original order, independent of the display filter.
    std::vector<std::size_t> work;
    std::vector<std::size_t> records;
    std::vector<Reference> order;
};

struct Entry {
    Tick start;
    std::string key;
    Reference ref;

    bool operator<(const Entry& other) const {
        return std::tie(start, key) < std::tie(other.start, other.key);
    }
};

class CalendarView {
public:
    CalendarView(Locations locations, bool include_unassigned, Types types)
        : locations_(std::move(locations)), include_unassigned_(include_unassigned), types_(std::move(types)) {}

    bool includes(const std::string& kind) const {
        return !types_ || types_->count(kind) != 0;
    }

    Timeline plan(const std::vector<LocatedEvent>& shifts, const std::vector<LocatedEvent>& bookings,
                  const std::vector<LocatedEvent>& blocks, const std::vector<Meeting>& meetings,
                  std::optional<Id> staff_user, const std::vector<Busy>& busy) const {
        Timeline result;
        std::vector<Entry> events;
        select_local("booking", bookings, events, &result.records);
        select_local("shift", shifts, events, &result.work);
        if (includes("block")) {
            select_local("block", blocks, events, nullptr);
        }
        if (includes("org_event")) {
            for (std::size_t i = 0; i < meetings.size(); ++i) {
                const auto& [start, id, author, participants] = meetings[i];
                if (staff_user && author != *staff_user &&
                    std::find(participants.begin(), participants.end(), *staff_user) == participants.end()) {
                    continue;
                }
                events.push_back({start, "org_event:" + std::to_string(id), {"org_event", i}});
            }
        }
        if (includes("google_busy")) {
            for (std::size_t i = 0; i < busy.size(); ++i) {
                const auto& [start, key, sites] = busy[i];
                // An absent restriction is global. An explicitly empty restriction matches no site.
                if (sites && std::none_of(sites->begin(), sites->end(), [this](Id id) {
                        return locations_.count(id) != 0;
                    })) {
                    continue;
                }
                events.push_back({start, key, {"google_busy", i}});
            }
        }

        // Equal starts use the public string ID, so booking:10 sorts before booking:2.
        std::stable_sort(events.begin(), events.end());
        result.order.reserve(events.size());
        for (auto& event : events) {
            result.order.push_back(std::move(event.ref));
        }
        return result;
    }

private:
    void select_local(const std::string& kind, const std::vector<LocatedEvent>& rows,
                      std::vector<Entry>& events, std::vector<std::size_t>* summary) const {
        const bool display = includes(kind);
        const bool unassigned = include_unassigned_ && kind != "block";
        for (std::size_t i = 0; i < rows.size(); ++i) {
            const auto& [location, start, key] = rows[i];
            const bool visible = location ? locations_.count(*location) != 0 : unassigned;
            if (!visible) {
                continue;
            }
            if (summary) {
                summary->push_back(i);
            }
            if (display) {
                events.push_back({start, key, {kind, i}});
            }
        }
    }

    Locations locations_;
    bool include_unassigned_;
    Types types_;
};

}  // namespace

PYBIND11_MODULE(_timeline, module) {
    namespace py = pybind11;
    py::class_<Timeline>(module, "Timeline")
        .def_readonly("work", &Timeline::work)
        .def_readonly("records", &Timeline::records)
        .def_readonly("order", &Timeline::order);
    py::class_<CalendarView>(module, "CalendarView")
        .def(py::init<Locations, bool, Types>(), py::arg("locations"), py::kw_only(),
             py::arg("include_unassigned"), py::arg("types"))
        .def("includes", &CalendarView::includes)
        .def("plan", &CalendarView::plan, py::kw_only(), py::arg("shifts"), py::arg("bookings"),
             py::arg("blocks"), py::arg("meetings"), py::arg("staff_user"), py::arg("busy"),
             py::call_guard<py::gil_scoped_release>());
}
