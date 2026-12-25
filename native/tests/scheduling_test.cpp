#include "scheduling.hpp"

#include <cassert>

void test_conflict_batch() {
    using namespace scheduling;

    const ConflictBatch batch({{40, 60}, {10, 25}, {20, 40}, {18, 19}, {70, 90}});
    using Slices = std::vector<ConflictBatch::Indices>;
    assert((batch.windows() == Slices{{1, 0}, {4, 4}}));
    const std::vector<Span> bookings{{0, 10}, {10, 20}, {20, 40}, {40, 55}, {60, 70}};
    assert((batch.matches(bookings) == Slices{{3, 4}, {1, 3}, {2, 3}, {1, 2}, {5, 5}}));
    assert((batch.matches({}) == Slices(5, {0, 0})));
    assert(ConflictBatch({}).matches(bookings).empty());
}

int main() {
    using namespace scheduling;

    test_conflict_batch();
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

    const std::vector<Span> blocked{{56, 68}, {13, 30}, {5, 23}, {30, 43}, {13, 30}, {90, 110}};
    const auto merged = merged_busy(blocked);
    assert(merged.size() == 3 && merged[0].start == 5 && merged[0].end == 43);
    assert(merged[1].start == 56 && merged[1].end == 68);
    assert(working_minutes({{-minute, minute / 2}, {minute, 3 * minute}}, {0, 2 * minute}) == 1);

    // Check the faster search against separate booking validation on each grid point.
    for (Tick earliest = -10; earliest < 130; earliest += 7) {
        for (Tick duration = 1; duration <= 44; ++duration) {
            const Search query{duration, earliest, 5};
            std::vector<Slot> expected;
            for (Tick start = 2; start < 132; start += 5) {
                if (fits({2, 132}, blocked, start, query)) {
                    expected.emplace_back(0, start);
                }
            }
            assert(free_slots({{9, {2, 132}, blocked}}, query, SlotPerStaff{}) == expected);
        }
    }
}
