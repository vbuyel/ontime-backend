#include "scheduling.hpp"

#include <tuple>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using namespace scheduling;
using Bounds = std::pair<Tick, Tick>;
using InputWindow = std::tuple<StaffId, Bounds, std::vector<Bounds>>;

std::vector<Span> spans(const std::vector<Bounds>& busy) {
    std::vector<Span> result;
    result.reserve(busy.size());
    for (const auto& [start, end] : busy) {
        result.push_back({start, end});
    }
    return result;
}

}  // namespace

PYBIND11_MODULE(_scheduling, module) {
    pybind11::class_<ConflictBatch>(module, "ConflictBatch")
        .def(pybind11::init([](const std::vector<Bounds>& events) {
            return ConflictBatch(spans(events));
        }))
        .def("windows", &ConflictBatch::windows)
        .def("matches", [](const ConflictBatch& batch, const std::vector<Bounds>& bookings) {
            return batch.matches(spans(bookings));
        });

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
}
