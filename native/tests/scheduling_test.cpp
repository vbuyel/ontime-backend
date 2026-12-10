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
}
