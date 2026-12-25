#include "availability.hpp"

#include <cassert>

int main() {
    using namespace scheduling;
    const BusyIndex google({
        {{0, 15}, std::nullopt, std::vector<LocationId>{10}},
        {{75, 90}, 9, std::nullopt},
    });
    const std::vector<LocatedSpan> shifts{
        {7, 10, {0, 60}}, {7, 11, {60, 120}}, {9, 10, {0, 60}}, {9, 10, {60, 120}},
    };
    const std::vector<Reservation> local{
        {7, 5, {30, 75}}, {7, std::nullopt, {90, 105}}, {9, 8, {15, 30}}, {9, 9, {25, 45}},
    };
    const Search query{15, 0, 15};
    const Availability plan(shifts, local, google, std::nullopt, {});
    assert(!plan.offered(7, 10, 0, query));
    assert(plan.offered(7, 10, 15, query) == 0);
    assert(!plan.offered(7, 10, 75, query));
    assert(plan.offered(7, 11, 75, query) == 1);
    assert(!plan.offered(9, 10, 75, query));
    assert(!plan.offered(9, 10, 76, query));
    assert(!plan.offered(7, 11, 60, query));
    assert(!plan.cache_day(7));
    const auto* cached = plan.cache_day(9);
    assert(cached && cached->indices.size() == 2 && cached->busy.size() == 2);
    assert(cached->busy[0].start == 0 && cached->busy[0].end == 45);
    assert(plan.cache_day(42)->indices.empty());

    const Availability moving(shifts, local, google, 5, {});
    assert(moving.offered(7, 11, 60, query) == 1);
    assert(!moving.offered(7, 11, 90, query));
    assert(!moving.cache_day(7));
    assert(!moving.offered(9, 10, 30, query));
    const auto slots = moving.slots(query, 45, FirstStaffAtTime{});
    assert((slots == std::vector<Slot>{{0, 15}, {0, 30}}));
    assert(moving.count(query, 44) == 1);
    assert(moving.count(query, 45) == 2);
    assert(moving.count({15, 1, 15}, 60) == 4);

    const Availability hits({{9, std::nullopt, {0, 120}}}, {}, google, std::nullopt, {{9, {{0, 45}}}});
    assert(hits.count(query, 120) == 5);
}
