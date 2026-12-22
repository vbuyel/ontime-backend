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

template <typename Time>
struct Interval {
    Time start;
    Time end;

    bool overlaps(const Interval& other) const {
        return start < other.end && other.start < end;
    }
};

using Span = Interval<Tick>;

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
