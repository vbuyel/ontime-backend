#include "scheduling.hpp"

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <map>
#include <optional>
#include <stdexcept>
#include <tuple>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using scheduling::Span;
using scheduling::Tick;
using Id = std::int64_t;
using Site = std::optional<Id>;
using Bounds = std::pair<Tick, Tick>;
using LocalDay = std::tuple<Id, Tick, Tick, Tick>;
using Shift = std::tuple<Id, Site, Bounds>;
using Busy = std::tuple<std::optional<Id>, std::optional<std::vector<Id>>, Bounds>;
using Resource = std::pair<Id, Id>;
using Scope = std::pair<std::optional<Id>, Site>;

// Leave room for grid alignment, interval differences and the end of a visit.
// All Python datetimes and supported service durations fit within this range.
void check_time(Tick value) {
    constexpr Tick limit = std::numeric_limits<Tick>::max() / 4;
    if (value < -limit || value > limit) {
        throw std::out_of_range("Time outside the scheduling range");
    }
}

// Store one list per scope, rather than copying all events into every shift.
class BusyCalendar {
public:
    explicit BusyCalendar(const std::vector<Busy>& events) {
        for (const auto& [staff, sites, bounds] : events) {
            const auto [start, end] = bounds;
            if (start >= end) {
                continue;
            }
            if (!sites) {
                entries_[{staff, std::nullopt}].push_back({start, end});
            } else {
                // An empty manager assignment blocks no sites.
                for (Id site : *sites) {
                    entries_[{staff, site}].push_back({start, end});
                }
            }
        }
        for (auto& [scope, intervals] : entries_) {
            coalesce(intervals);
        }
    }

    std::vector<Span> overlapping(Id staff, Id site, Span work) const {
        std::vector<Span> result;
        append(result, {std::nullopt, std::nullopt}, work);
        append(result, {staff, std::nullopt}, work);
        append(result, {std::nullopt, site}, work);
        append(result, {staff, site}, work);
        return result;
    }

private:
    static void coalesce(std::vector<Span>& intervals) {
        std::sort(intervals.begin(), intervals.end(), [](Span a, Span b) { return a.start < b.start; });
        std::size_t count = 0;
        for (const auto interval : intervals) {
            if (count && intervals[count - 1].end >= interval.start) {
                auto& last = intervals[count - 1];
                last.end = std::max(last.end, interval.end);
            } else {
                intervals[count++] = interval;
            }
        }
        intervals.resize(count);
    }

    void append(std::vector<Span>& result, Scope key, Span work) const {
        const auto found = entries_.find(key);
        if (found == entries_.end()) {
            return;
        }
        const auto& intervals = found->second;
        // A meeting ending at the start of the shift leaves that start free.
        auto it = std::upper_bound(intervals.begin(), intervals.end(), work.start,
                                   [](Tick time, Span busy) { return time < busy.end; });
        while (it != intervals.end() && it->start < work.end) {
            result.push_back(*it++);
        }
    }

    std::map<Scope, std::vector<Span>> entries_;
};

struct DayWindow {
    Tick earliest;
    Tick midnight;
    Tick horizon;
};

class LocationSearch {
public:
    LocationSearch(const std::vector<LocalDay>& days, Tick now, Tick duration, Tick step)
        : search_{duration, now, step} {
        search_.validate();
        check_time(now);
        check_time(duration);
        check_time(step);
        // Python resolves each local midnight separately, including 23- and 25-hour days.
        for (const auto& [site, start, midnight, horizon] : days) {
            check_time(start);
            check_time(midnight);
            check_time(horizon);
            if (midnight <= std::max(start, now) || horizon <= start) {
                continue;
            }
            if (!days_.try_emplace(site, DayWindow{std::max(start, now), midnight, horizon}).second) {
                throw std::invalid_argument("Duplicate location");
            }
            if (!bounds_) {
                bounds_ = {start, horizon};
            } else {
                bounds_->first = std::min(bounds_->first, start);
                bounds_->second = std::max(bounds_->second, horizon);
            }
        }
    }

    std::optional<Bounds> bounds() const { return bounds_; }

    std::vector<scheduling::Slot> slots(const std::vector<Shift>& shifts, const std::vector<Busy>& busy) const {
        const BusyCalendar calendar(busy);
        std::vector<scheduling::WorkWindow> windows;
        std::vector<std::size_t> sources;
        std::map<Resource, Id> ranks;
        for (std::size_t i = 0; i < shifts.size(); ++i) {
            const auto& [staff, site, hours] = shifts[i];
            if (!site) {
                continue;
            }
            auto day = days_.find(*site);
            if (day == days_.end()) {
                continue;
            }
            auto span = clip(hours, day->second);
            if (!span) {
                continue;
            }
            ranks.try_emplace({staff, *site}, 0);
            sources.push_back(i);
            windows.push_back({staff, *span, calendar.overlapping(staff, *site, *span)});
        }

        // SlotPerStaff deduplicates by (time, key). Dense ranks extend that ordering
        // to (time, staff, site) without packing two 64-bit IDs into a single integer.
        Id rank = 0;
        for (auto& [resource, value] : ranks) {
            value = rank++;
        }
        for (std::size_t i = 0; i < windows.size(); ++i) {
            const auto& [staff, site, hours] = shifts[sources[i]];
            windows[i].staff_id = ranks.at({staff, *site});
        }
        auto matches = scheduling::free_slots(windows, search_, scheduling::SlotPerStaff{});
        for (auto& [index, time] : matches) {
            index = sources[index];
        }
        return matches;
    }

private:
    std::optional<Span> clip(Bounds shift, const DayWindow& day) const {
        check_time(shift.first);
        check_time(shift.second);
        Tick first = shift.first;
        if (first < day.earliest) {
            // Moving the start to midnight must not change the original shift's grid.
            const Tick remainder = (day.earliest - first) % search_.step;
            first = day.earliest + (remainder ? search_.step - remainder : 0);
        }
        // A visit may finish tomorrow. Its start must stay strictly before midnight.
        const Tick end = std::min({shift.second, day.horizon, day.midnight - 1 + search_.duration});
        if (first >= day.midnight || first + search_.duration > end) {
            return std::nullopt;
        }
        return Span{first, end};
    }

    scheduling::Search search_;
    std::map<Id, DayWindow> days_;
    std::optional<Bounds> bounds_;
};

}  // namespace

PYBIND11_MODULE(_location_slots, module) {
    namespace py = pybind11;
    py::class_<LocationSearch>(module, "LocationSearch")
        .def(py::init<const std::vector<LocalDay>&, Tick, Tick, Tick>(),
             py::arg("days"), py::arg("now"), py::arg("duration"), py::arg("step"))
        .def_property_readonly("bounds", &LocationSearch::bounds)
        .def("slots", &LocationSearch::slots, py::call_guard<py::gil_scoped_release>());
}
