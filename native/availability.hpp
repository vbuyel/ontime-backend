#pragma once

#include "scheduling.hpp"

namespace scheduling {

using RecordId = std::int64_t;
using Location = std::optional<LocationId>;

struct Reservation {
    StaffId staff_id;
    std::optional<RecordId> record_id;
    Span span;
};

class Availability {
public:
    Availability(std::vector<LocatedSpan> shifts, const std::vector<Reservation>& local,
                 const BusyIndex& external, std::optional<RecordId> moving,
                 std::map<StaffId, std::vector<Span>> cached)
        : shifts_(std::move(shifts)), moving_(moving) {
        if (moving && !cached.empty()) {
            throw std::invalid_argument("Rescheduling requires a fresh calendar");
        }
        std::map<StaffId, std::vector<Span>> occupied;
        for (const auto& item : local) {
            // A block has no record ID and always applies, including during a move.
            if (!moving || item.record_id != moving) {
                occupied[item.staff_id].push_back(item.span);
            }
        }
        for (std::size_t i = 0; i < shifts_.size(); ++i) {
            const auto& shift = shifts_[i];
            auto& locations = schedule_[shift.staff_id];
            auto [entry, inserted] = locations.try_emplace(shift.location_id);
            auto& group = entry->second;
            group.indices.push_back(i);
            if (!inserted) {
                continue;
            }
            auto hit = cached.find(shift.staff_id);
            if (hit != cached.end()) {
                // A cached single-location day already includes its Google events.
                group.busy = merged_busy(std::move(hit->second));
                continue;
            }
            auto busy = occupied[shift.staff_id];
            for (auto index : external.matching(shift.staff_id, shift.location_id)) {
                busy.push_back(external.span(index));
            }
            group.busy = merged_busy(std::move(busy));
        }
    }

    struct Day {
        std::vector<std::size_t> indices;
        std::vector<Span> busy;
    };

    // The cache key contains staff and date, but no location or record being moved.
    const Day* cache_day(StaffId staff) const {
        if (moving_) {
            return nullptr;
        }
        const auto found = schedule_.find(staff);
        if (found == schedule_.end()) {
            static const Day empty;
            return &empty;
        }
        const auto& locations = found->second;
        return locations.size() == 1 ? &locations.begin()->second : nullptr;
    }

    std::optional<std::size_t> offered(StaffId staff, Location location, Tick start, Search search) const {
        search.validate();
        for (std::size_t i = 0; i < shifts_.size(); ++i) {
            const auto& shift = shifts_[i];
            if (shift.staff_id != staff || (location && location != shift.location_id)) {
                continue;
            }
            if (fits(shift.span, busy_for(shift), start, search)) {
                return i;
            }
        }
        return std::nullopt;
    }

    std::vector<Slot> slots(Search search, Tick start_before, const SlotPolicy& policy) const {
        SlotCollector collector(search);
        for (std::size_t i = 0; i < shifts_.size(); ++i) {
            const auto& shift = shifts_[i];
            collector.add(i, policy.staff_key(shift.staff_id), shift.span, busy_for(shift), start_before);
        }
        return collector.slots();
    }

    std::size_t count(Search search, Tick finish_by) const {
        SlotCollector collector(search);
        for (std::size_t i = 0; i < shifts_.size(); ++i) {
            const auto& shift = shifts_[i];
            const Span clipped{shift.span.start, std::min(shift.span.end, finish_by)};
            collector.add(i, shift.staff_id, clipped, busy_for(shift));
        }
        return collector.count();
    }

private:
    const std::vector<Span>& busy_for(const LocatedSpan& shift) const {
        return schedule_.at(shift.staff_id).at(shift.location_id).busy;
    }

    std::vector<LocatedSpan> shifts_;
    std::optional<RecordId> moving_;
    std::map<StaffId, std::map<Location, Day>> schedule_;
};

}  // namespace scheduling
