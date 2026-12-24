#pragma once

#include "scheduling.hpp"

namespace scheduling {

using OrganizationId = std::int64_t;

struct StaffSchedule {
    OrganizationId organization;
    std::vector<Tick> durations;
    std::vector<Span> shifts;
    std::vector<Span> busy;
};

struct Opening {
    std::size_t member;
    std::size_t shift;
    Tick start;
};

// Every longer service also needs the time occupied by the shortest service.
inline std::map<OrganizationId, Opening> nearest_openings(
    std::vector<StaffSchedule> days, Tick earliest, Tick step
) {
    std::map<OrganizationId, Opening> result;
    for (std::size_t i = 0; i < days.size(); ++i) {
        auto& day = days[i];
        if (day.durations.empty() || day.shifts.empty()) {
            continue;
        }
        const auto duration = *std::min_element(day.durations.begin(), day.durations.end());
        const Search query{duration, earliest, step};
        query.validate();
        auto best = result.find(day.organization);
        if (best != result.end() && best->second.start == earliest) {
            continue;
        }
        const auto busy = merged_busy(std::move(day.busy));
        for (std::size_t j = 0; j < day.shifts.size(); ++j) {
            const auto shift = day.shifts[j];
            if (best != result.end() && shift.start >= best->second.start) {
                continue;
            }
            // Equal starts retain the first staff member and the original shift's timezone.
            const auto start = OpeningCursor(shift, busy, query).next();
            if (start && (best == result.end() || *start < best->second.start)) {
                best = result.insert_or_assign(day.organization, Opening{i, j, *start}).first;
            }
        }
    }
    return result;
}

}  // namespace scheduling
