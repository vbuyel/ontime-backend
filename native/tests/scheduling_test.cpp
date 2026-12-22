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
}
