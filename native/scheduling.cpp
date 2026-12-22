#include "scheduling.hpp"

#include <tuple>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using namespace scheduling;
using Bounds = std::pair<Tick, Tick>;
using InputWindow = std::tuple<StaffId, Bounds, std::vector<Bounds>>;
using InputLocatedSpan = std::tuple<StaffId, std::optional<LocationId>, Bounds>;
using InputBusySpan = std::tuple<Bounds, std::optional<StaffId>, std::optional<std::vector<LocationId>>>;

std::vector<Span> spans(const std::vector<Bounds>& busy) {
    std::vector<Span> result;
    result.reserve(busy.size());
    for (const auto& [start, end] : busy) {
        result.push_back({start, end});
    }
    return result;
}

std::vector<LocatedSpan> located_spans(const std::vector<InputLocatedSpan>& input) {
    std::vector<LocatedSpan> result;
    result.reserve(input.size());
    for (const auto& [staff, location, bounds] : input) {
        result.push_back({staff, location, {bounds.first, bounds.second}});
    }
    return result;
}

}  // namespace

PYBIND11_MODULE(_scheduling, module) {
    module.def(
        "free_slots",
        [](const std::vector<InputWindow>& input, Tick duration, Tick earliest, Tick step, bool per_staff) {
            std::vector<WorkWindow> windows;
            windows.reserve(input.size());
            for (const auto& [staff, work, busy] : input) {
                windows.push_back({staff, {work.first, work.second}, spans(busy)});
            }
            const Search search{duration, earliest, step};
            if (per_staff) {
                return free_slots(windows, search, SlotPerStaff{});
            }
            return free_slots(windows, search, FirstStaffAtTime{});
        }
    );
    module.def(
        "can_book",
        [](Bounds work, const std::vector<Bounds>& busy, Tick start, Tick duration, Tick earliest, Tick step) {
            const Search search{duration, earliest, step};
            search.validate();
            return fits({work.first, work.second}, spans(busy), start, search);
        }
    );
    module.def("working_minutes", [](const std::vector<Bounds>& shifts, Bounds bounds) {
        return working_minutes(spans(shifts), {bounds.first, bounds.second});
    });
    module.def(
        "calendar_workload",
        [](const std::vector<InputLocatedSpan>& shifts, const std::vector<InputLocatedSpan>& bookings, Bounds bounds) {
            return calendar_workload(located_spans(shifts), located_spans(bookings), {bounds.first, bounds.second});
        }
    );
    pybind11::class_<BusyIndex>(module, "BusyIndex")
        .def(pybind11::init([](std::vector<InputBusySpan> input) {
            std::vector<ScopedBusySpan> busy;
            busy.reserve(input.size());
            for (auto& [bounds, staff, locations] : input) {
                busy.push_back({{bounds.first, bounds.second}, staff, std::move(locations)});
            }
            return BusyIndex(std::move(busy));
        }))
        .def(
            "matching",
            [](const BusyIndex& index, StaffId staff, std::optional<LocationId> location,
               std::optional<Bounds> bounds) {
                std::optional<Span> span;
                if (bounds) {
                    span = Span{bounds->first, bounds->second};
                }
                return index.matching(staff, location, span);
            }
        );
}
