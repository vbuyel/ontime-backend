#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <map>
#include <optional>
#include <stdexcept>
#include <utility>
#include <vector>

namespace scheduling {

using Tick = std::int64_t;
using StaffId = std::int64_t;
using LocationId = std::int64_t;

template <typename Time>
struct Interval {
    Time start;
    Time end;

    bool overlaps(const Interval& other) const {
        return start < other.end && other.start < end;
    }
};

using Span = Interval<Tick>;

struct LocatedSpan {
    StaffId staff_id;
    std::optional<LocationId> location_id;
    Span span;
};

inline Span intersect(Span first, Span second) {
    return {std::max(first.start, second.start), std::min(first.end, second.end)};
}

inline double minutes(Span span) {
    constexpr double microseconds_per_second = 1'000'000;
    return static_cast<double>(std::max(Tick{0}, span.end - span.start)) / microseconds_per_second / 60;
}

inline std::pair<double, double> calendar_workload(
    const std::vector<LocatedSpan>& shifts, const std::vector<LocatedSpan>& bookings, Span bounds
) {
    std::map<StaffId, std::vector<std::pair<std::optional<LocationId>, Span>>> work_by_staff;
    double capacity = 0;
    for (const auto& shift : shifts) {
        const auto clipped = intersect(shift.span, bounds);
        if (clipped.start < clipped.end) {
            capacity += minutes(clipped);
            work_by_staff[shift.staff_id].emplace_back(shift.location_id, clipped);
        }
    }

    double occupied = 0;
    for (const auto& booking : bookings) {
        const auto work = work_by_staff.find(booking.staff_id);
        if (work == work_by_staff.end()) {
            continue;
        }
        for (const auto& [location_id, span] : work->second) {
            if (!booking.location_id || booking.location_id == location_id) {
                occupied += minutes(intersect(booking.span, span));
            }
        }
    }
    return {capacity, occupied};
}

struct ScopedBusySpan {
    Span span;
    std::optional<StaffId> staff_id;
    std::optional<std::vector<LocationId>> location_ids;

    bool applies(StaffId staff, std::optional<LocationId> location) const {
        if (staff_id && *staff_id != staff) {
            return false;
        }
        return !location_ids ||
               (location && std::find(location_ids->begin(), location_ids->end(), *location) != location_ids->end());
    }
};

class BusyIndex {
public:
    explicit BusyIndex(std::vector<ScopedBusySpan> entries) : entries_(std::move(entries)) {}

    std::vector<std::size_t> matching(
        StaffId staff, std::optional<LocationId> location, std::optional<Span> booking = std::nullopt
    ) const {
        std::vector<std::size_t> found;
        for (std::size_t index = 0; index < entries_.size(); ++index) {
            const auto& entry = entries_[index];
            if (entry.applies(staff, location) && (!booking || booking->overlaps(entry.span))) {
                found.push_back(index);
            }
        }
        return found;
    }

private:
    std::vector<ScopedBusySpan> entries_;
};

struct WorkWindow {
    StaffId staff_id;
    Span work;
    std::vector<Span> busy;
};

struct Search {
    Tick duration;
    Tick earliest;
    Tick step;

    void validate() const {
        if (duration <= 0 || step <= 0) {
            throw std::invalid_argument("Slot duration and step must be positive");
        }
    }
};

inline bool fits(Span work, const std::vector<Span>& busy, Tick start, const Search& search) {
    if (start < std::max(work.start, search.earliest) ||
        start + search.duration > work.end ||
        (start - work.start) % search.step != 0) {
        return false;
    }

    const Span candidate{start, start + search.duration};
    return std::none_of(busy.begin(), busy.end(), [&candidate](const Span& block) {
        return candidate.overlaps(block);
    });
}

class SlotPolicy {
public:
    virtual ~SlotPolicy() = default;
    virtual std::optional<StaffId> staff_key(StaffId staff_id) const = 0;
};

class FirstStaffAtTime final : public SlotPolicy {
public:
    std::optional<StaffId> staff_key(StaffId) const override {
        return std::nullopt;
    }
};

class SlotPerStaff final : public SlotPolicy {
public:
    std::optional<StaffId> staff_key(StaffId staff_id) const override {
        return staff_id;
    }
};

using Slot = std::pair<std::size_t, Tick>;

inline std::vector<Slot> free_slots(
    const std::vector<WorkWindow>& windows, const Search& search, const SlotPolicy& policy
) {
    search.validate();
    std::map<std::pair<Tick, std::optional<StaffId>>, std::size_t> selected;
    for (std::size_t index = 0; index < windows.size(); ++index) {
        const auto& window = windows[index];
        const auto staff = policy.staff_key(window.staff_id);
        for (auto start = window.work.start; start + search.duration <= window.work.end; start += search.step) {
            if (fits(window.work, window.busy, start, search)) {
                selected.try_emplace(std::make_pair(start, staff), index);
            }
        }
    }

    std::vector<Slot> result;
    result.reserve(selected.size());
    for (const auto& [key, index] : selected) {
        result.emplace_back(index, key.first);
    }
    return result;
}

}  // namespace scheduling
