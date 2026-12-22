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

inline Tick working_minutes(const std::vector<Span>& shifts, Span bounds) {
    Tick seconds = 0;
    for (const auto& shift : shifts) {
        const auto clipped = intersect(shift, bounds);
        if (clipped.end > clipped.start) {
            // The cabinet sums whole seconds per shift before converting to minutes.
            seconds += (clipped.end - clipped.start) / 1'000'000;
        }
    }
    return seconds / 60;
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
    explicit BusyIndex(std::vector<ScopedBusySpan> entries) : entries_(std::move(entries)) {
        for (std::size_t i = 0; i < entries_.size(); ++i) {
            const auto staff = entries_[i].staff_id;
            if (staff) {
                by_staff_[*staff].push_back(i);
            } else {
                shared_.push_back(i);
            }
        }
    }

    std::vector<std::size_t> matching(
        StaffId staff, std::optional<LocationId> location, std::optional<Span> booking = std::nullopt
    ) const {
        std::vector<std::size_t> found;
        const auto collect = [&](const std::vector<std::size_t>& indices) {
            for (auto index : indices) {
                const auto& entry = entries_[index];
                if (entry.applies(staff, location) && (!booking || booking->overlaps(entry.span))) {
                    found.push_back(index);
                }
            }
        };
        collect(shared_);
        if (auto match = by_staff_.find(staff); match != by_staff_.end()) {
            const auto middle = found.size();
            collect(match->second);
            std::inplace_merge(found.begin(), found.begin() + middle, found.end());
        }
        return found;
    }

private:
    std::vector<ScopedBusySpan> entries_;
    std::vector<std::size_t> shared_;
    std::map<StaffId, std::vector<std::size_t>> by_staff_;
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

// Keep the grid anchored to the shift, even when an appointment ends between two grid points.
inline std::optional<Tick> first_start(Span work, Tick earliest, const Search& search) {
    const auto start = std::max(work.start, earliest);
    if (start >= work.end) {
        return std::nullopt;
    }
    const auto offset = (start - work.start) % search.step;
    const auto delay = offset == 0 ? 0 : search.step - offset;
    if (work.end - start < search.duration || delay > work.end - start - search.duration) {
        return std::nullopt;
    }
    return start + delay;
}

inline bool fits(Span work, const std::vector<Span>& busy, Tick start, const Search& search) {
    if (first_start(work, std::max(start, search.earliest), search) != start) {
        return false;
    }

    const Span candidate{start, start + search.duration};
    return std::none_of(busy.begin(), busy.end(), [&candidate](const Span& block) {
        return candidate.overlaps(block);
    });
}

inline std::vector<Span> merged_busy(std::vector<Span> spans) {
    std::sort(spans.begin(), spans.end(), [](Span a, Span b) { return a.start < b.start; });
    std::size_t size = 0;
    for (auto block : spans) {
        if (size && block.start <= spans[size - 1].end) {
            spans[size - 1].end = std::max(spans[size - 1].end, block.end);
        } else {
            spans[size++] = block;
        }
    }
    spans.resize(size);
    return spans;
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
        auto start = first_start(window.work, search.earliest, search);
        if (!start) {
            continue;
        }
        const auto busy = merged_busy(window.busy);
        auto block = busy.begin();
        while (start) {
            while (block != busy.end() && block->end <= *start) {
                ++block;
            }
            if (block != busy.end() && block->start < *start + search.duration) {
                start = first_start(window.work, block->end, search);
                ++block;
                continue;
            }
            selected.try_emplace(std::make_pair(*start, staff), index);
            if (window.work.end - *start - search.duration < search.step) {
                break;
            }
            *start += search.step;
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
