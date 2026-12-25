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

    Span span(std::size_t index) const { return entries_.at(index).span; }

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

// Each batch belongs to one staff member, between two changes to OnTime bookings.
class ConflictBatch {
public:
    using Indices = std::pair<std::size_t, std::size_t>;

    explicit ConflictBatch(const std::vector<Span>& events) {
        edges_.reserve(2 * events.size());
        for (std::size_t i = 0; i < events.size(); ++i) {
            const auto event = events[i];
            if (event.end <= event.start) {
                throw std::invalid_argument("Calendar events must have a positive duration");
            }
            edges_.push_back({event.start, i, true});
            edges_.push_back({event.end, i, false});
        }
        // Open before closing at a shared boundary so adjacent database windows coalesce.
        std::sort(edges_.begin(), edges_.end(), [](const Edge& a, const Edge& b) {
            return a.time != b.time ? a.time < b.time : a.opens > b.opens;
        });
    }

    // Return the source indices of the left and right endpoints for each query window.
    std::vector<Indices> windows() const {
        std::vector<Indices> result;
        std::size_t active = 0;
        std::size_t first = 0;
        for (const auto& edge : edges_) {
            if (edge.opens) {
                if (active++ == 0) {
                    first = edge.event;
                }
            } else if (--active == 0) {
                result.emplace_back(first, edge.event);
            }
        }
        return result;
    }

    // One half-open slice per original event. The database excludes overlapping
    // appointments for the same staff member, so both cursors only advance.
    std::vector<Indices> matches(const std::vector<Span>& bookings) const {
        for (std::size_t i = 0; i < bookings.size(); ++i) {
            const auto& booking = bookings[i];
            if (booking.start >= booking.end || (i && bookings[i - 1].end > booking.start)) {
                throw std::invalid_argument("Bookings must be ordered and disjoint");
            }
        }
        std::vector<Indices> slices(edges_.size() / 2);
        std::size_t first = 0;
        std::size_t stop = 0;
        for (const auto& edge : edges_) {
            if (edge.opens) {
                while (first < bookings.size() && bookings[first].end <= edge.time) {
                    ++first;
                }
                slices[edge.event].first = first;
            } else {
                while (stop < bookings.size() && bookings[stop].start < edge.time) {
                    ++stop;
                }
                slices[edge.event].second = stop;
            }
        }
        return slices;
    }

private:
    struct Edge {
        Tick time;
        std::size_t event;
        bool opens;
    };

    std::vector<Edge> edges_;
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

// Walk a shift on its original grid. The catalog only reads the first result.
class OpeningCursor {
public:
    OpeningCursor(Span work, const std::vector<Span>& busy, Search search)
        : work_(work), search_(search), block_(busy.begin()), end_(busy.end()) {
        search_.validate();
        start_ = first_start(work, search.earliest, search);
        if (start_) {
            block_ = std::upper_bound(block_, end_, *start_, [](Tick time, Span span) { return time < span.end; });
        }
    }

    std::optional<Tick> next() {
        while (start_) {
            while (block_ != end_ && block_->end <= *start_) {
                ++block_;
            }
            if (block_ != end_ && block_->start < *start_ + search_.duration) {
                start_ = first_start(work_, block_->end, search_);
                ++block_;
                continue;
            }
            const auto result = *start_;
            if (work_.end - result - search_.duration < search_.step) {
                start_.reset();
            } else {
                *start_ += search_.step;
            }
            return result;
        }
        return std::nullopt;
    }

private:
    Span work_;
    Search search_;
    std::optional<Tick> start_;
    std::vector<Span>::const_iterator block_;
    std::vector<Span>::const_iterator end_;
};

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

class SlotCollector {
public:
    explicit SlotCollector(Search search) : search_(search) {
        search_.validate();
    }

    // Busy periods are disjoint and ordered. Search is anchored to the original shift start.
    void add(std::size_t index, std::optional<StaffId> key, Span work, const std::vector<Span>& busy,
             std::optional<Tick> start_before = std::nullopt) {
        OpeningCursor cursor(work, busy, search_);
        while (auto start = cursor.next()) {
            if (start_before && *start >= *start_before) {
                break;
            }
            selected_.try_emplace(std::make_pair(*start, key), index);
        }
    }

    std::size_t count() const { return selected_.size(); }

    std::vector<Slot> slots() const {
        std::vector<Slot> result;
        result.reserve(count());
        for (const auto& [key, index] : selected_) {
            result.emplace_back(index, key.first);
        }
        return result;
    }

private:
    Search search_;
    std::map<std::pair<Tick, std::optional<StaffId>>, std::size_t> selected_;
};

inline std::vector<Slot> free_slots(
    const std::vector<WorkWindow>& windows, const Search& search, const SlotPolicy& policy
) {
    SlotCollector collector(search);
    for (std::size_t i = 0; i < windows.size(); ++i) {
        const auto& window = windows[i];
        collector.add(i, policy.staff_key(window.staff_id), window.work, merged_busy(window.busy));
    }
    return collector.slots();
}

}  // namespace scheduling
