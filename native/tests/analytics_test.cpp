#include "analytics.hpp"

#include <cassert>

int main() {
    using namespace analytics;
    assert(rounded_divide(101, 2) == 50);
    assert(rounded_divide(103, 2) == 52);
    assert(rounded_divide(-103, 2) == -52);
    assert(load_percent(60, 480) == 12);
    assert(load_percent(180, 480) == 38);
    assert(!load_percent(0, 0));
    assert(!Totals{}.average_cents());
    assert(!Totals{}.change(0));

    constexpr Number minute = 60'000'000;
    Report data, previous;
    previous.add(30, 2, {4, "A"}, {9, "Cut"}, 1, 0, 2000, minute);
    data.add(31, 2, {4, "A"}, {9, "Cut"}, 1, 1, 1250, 29 * minute + minute / 2);
    data.add(31, 2, {4, "A"}, {2, "Trim"}, 1, 0, 1750, minute / 2);
    data.add(33, 5, {6, "B"}, {9, "Cut"}, 1, 1, 1000, minute);
    data.add(33, std::nullopt, {6, "B"}, {9, "Cut"}, 1, 1, 2000, minute);
    assert(data.total().records == 4 && data.total().cents == 6000);
    assert(data.daily(31, 33)[1].records == 0);
    assert(data.top_services().front().first.first == 9);
    assert(data.top_staff().front().first.first == 4);
    assert(data.statuses().front().second == 1);
    const auto sites = data.locations({5, 2, 1}, previous, {{2, {{4, 60}}}, {1, {{7, 45}}}}, "load_pct");
    assert(sites.rows[0].id == 2 && sites.rows[0].load == 50);
    assert(sites.rows[0].top_service == "Trim" && sites.rows[0].change == 50);
    assert(sites.rows[1].load == 0 && !sites.rows[2].load && sites.average_load == 25);
    const auto staff = data.managers({{9, {2, 5}}, {7, {2}}, {2, {}}});
    assert(staff[0].first == 9 && staff[0].second.cents == 4000);
    assert(staff[1].second.cents == 3000 && staff[2].second.records == 0);
}
