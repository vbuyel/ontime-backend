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
