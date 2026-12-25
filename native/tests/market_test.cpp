#include "market.hpp"

#include <cassert>

int main() {
    using namespace scheduling;
    const std::vector<StaffSchedule> days{
        {1, {60, 30}, {{90, 150}, {5, 65}}, {{6, 12}, {9, 18}}},
        {2, {45}, {{0, 60}}, {{0, 15}}},
        {3, {}, {{0, 60}}, {}},
        {2, {15}, {{0, 60}}, {}},
        {4, {30}, {{0, 60}}, {{15, 60}}},
        {5, {30}, {}, {}},
    };
    const auto best = nearest_openings(days, 1, 15);
    assert(best.size() == 2);
    assert(best.at(1).member == 0 && best.at(1).shift == 1 && best.at(1).start == 20);
    assert(best.at(2).member == 1 && best.at(2).start == 15);
    assert(nearest_openings(days, 0, 15).at(2).member == 3);
    assert(nearest_openings(days, 121, 15).empty());
}
