#include "scheduling.hpp"

#include <cassert>

int main() {
    using namespace scheduling;

    const Span shift{0, 120};
    const std::vector<Span> busy{{30, 60}, {90, 105}};
    const Search search{30, 0, 15};
    assert(fits(shift, busy, 0, search));
    assert(fits(shift, busy, 60, search));
    assert(!fits(shift, busy, 15, search));
    assert(!fits(shift, busy, 65, search));
    assert(!fits(shift, busy, 105, search));
    assert(!fits(shift, busy, 0, {30, 1, 15}));
    assert((free_slots({{1, shift, busy}}, search, FirstStaffAtTime{}) == std::vector<Slot>{{0, 0}, {0, 60}}));

    const std::vector<WorkWindow> windows{
        {4, {0, 45}, {}},
        {9, {0, 45}, {}},
        {4, {0, 45}, {}},
    };
    const std::vector<Slot> first{{0, 0}, {0, 15}};
    const std::vector<Slot> all{{0, 0}, {1, 0}, {0, 15}, {1, 15}};
    assert(free_slots(windows, search, FirstStaffAtTime{}) == first);
    assert(free_slots(windows, search, SlotPerStaff{}) == all);

    constexpr Tick minute = 60'000'000;
    const std::vector<LocatedSpan> shifts{
        {7, 10, {-15 * minute, 45 * minute}},
        {7, 11, {45 * minute, 75 * minute}},
        {9, 10, {0, 60 * minute}},
        {7, 10, {75 * minute, 90 * minute}},
    };
    const std::vector<LocatedSpan> bookings{
        {7, 10, {10 * minute, 30 * minute}},
        {7, 20, {30 * minute, 40 * minute}},
        {7, std::nullopt, {40 * minute, 55 * minute}},
        {9, 10, {45 * minute, 75 * minute}},
        {2, 10, {0, 60 * minute}},
    };
    const auto [capacity, occupied] = calendar_workload(shifts, bookings, {0, 60 * minute});
    assert(capacity == 120);
    assert(occupied == 50);

    const BusyIndex busy_index({
        {{0, 30}, std::nullopt, std::nullopt},
        {{15, 45}, 7, std::vector<LocationId>{10}},
        {{15, 45}, 7, std::vector<LocationId>{11}},
        {{15, 45}, 8, std::nullopt},
        {{15, 45}, std::nullopt, std::vector<LocationId>{}},
        {{45, 60}, std::nullopt, std::nullopt},
        {{60, 75}, std::nullopt, std::nullopt},
    });
    assert((busy_index.matching(7, 10) == std::vector<std::size_t>{0, 1, 5, 6}));
    assert((busy_index.matching(7, 10, Span{30, 60}) == std::vector<std::size_t>{1, 5}));
    assert((busy_index.matching(7, std::nullopt, Span{30, 60}) == std::vector<std::size_t>{5}));
}
