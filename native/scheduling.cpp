#include "availability.hpp"
#include "calendar_export.hpp"
#include "market.hpp"

#include <tuple>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using namespace scheduling;
using Bounds = std::pair<Tick, Tick>;
using InputReservation = std::tuple<StaffId, std::optional<RecordId>, Bounds>;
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
    using MarketDay = std::tuple<OrganizationId, std::vector<Tick>, std::vector<Bounds>, std::vector<Bounds>>;
    module.def("nearest_openings", [](std::vector<MarketDay> days, Tick earliest, Tick step) {
        std::vector<StaffSchedule> input;
        input.reserve(days.size());
        for (auto& [org, durations, work, busy] : days) {
            input.push_back({org, std::move(durations), spans(work), spans(busy)});
        }
        std::map<OrganizationId, std::tuple<std::size_t, std::size_t, Tick>> result;
        for (const auto& [org, slot] : nearest_openings(std::move(input), earliest, step)) {
            result.emplace(org, std::make_tuple(slot.member, slot.shift, slot.start));
        }
        return result;
    });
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

    pybind11::class_<Availability>(module, "Availability")
        .def(pybind11::init([](const std::vector<InputLocatedSpan>& shifts,
                               const std::vector<InputReservation>& local, const BusyIndex& external,
                               std::optional<RecordId> moving, const std::map<StaffId, std::vector<Bounds>>& cached) {
            std::vector<Reservation> reservations;
            reservations.reserve(local.size());
            for (const auto& [staff, record, bounds] : local) {
                reservations.push_back({staff, record, {bounds.first, bounds.second}});
            }
            std::map<StaffId, std::vector<Span>> hits;
            for (const auto& [staff, intervals] : cached) {
                hits.emplace(staff, spans(intervals));
            }
            return Availability(located_spans(shifts), reservations, external, moving, std::move(hits));
        }))
        .def("cache_day", [](const Availability& plan, StaffId staff) -> pybind11::object {
            const auto* day = plan.cache_day(staff);
            if (!day) {
                return pybind11::none();
            }
            std::vector<Bounds> blocked;
            blocked.reserve(day->busy.size());
            for (const auto& span : day->busy) {
                blocked.emplace_back(span.start, span.end);
            }
            return pybind11::make_tuple(day->indices, blocked);
        })
        .def("offered", [](const Availability& plan, StaffId staff, Location location, Tick start,
                           Tick duration, Tick earliest, Tick step) {
            return plan.offered(staff, location, start, {duration, earliest, step});
        })
        .def("slots", [](const Availability& plan, Tick duration, Tick earliest, Tick step, Tick end, bool per_staff) {
            const Search search{duration, earliest, step};
            if (per_staff) {
                return plan.slots(search, end, SlotPerStaff{});
            }
            return plan.slots(search, end, FirstStaffAtTime{});
        })
        .def("count", [](const Availability& plan, Tick start, Tick end, Tick step) {
            return plan.count({step, start, step}, end);
        });

    pybind11::enum_<RemoteState>(module, "RemoteState")
        .value("UNSEEN", RemoteState::unseen)
        .value("DELETED", RemoteState::deleted)
        .value("UNCHANGED", RemoteState::unchanged)
        .value("MODIFIED", RemoteState::modified);
    pybind11::enum_<ExportAction>(module, "ExportAction")
        .value("REMOVE", ExportAction::remove)
        .value("CREATE", ExportAction::create)
        .value("UPDATE", ExportAction::update)
        .value("REPLACE", ExportAction::replace);
    module.def("plan_exports", [](const std::vector<std::pair<std::string, bool>>& current,
                                  const std::vector<std::tuple<std::string, bool, RemoteState>>& previous,
                                  bool full) {
        std::vector<SavedEvent> saved;
        saved.reserve(previous.size());
        for (const auto& [key, same, state] : previous) {
            saved.push_back({key, same, state});
        }
        return plan_exports(current, saved, full);
    });
}
