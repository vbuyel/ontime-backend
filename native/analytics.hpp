#pragma once

#include <algorithm>
#include <cstdint>
#include <limits>
#include <map>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace analytics {

using Number = std::int64_t;
using Id = std::int64_t;
using Label = std::pair<Id, std::string>;
using MinutesByStaff = std::map<Id, Number>;
using Ratio = std::optional<double>;

inline Number checked_add(Number a, Number b) {
    if ((b > 0 && a > std::numeric_limits<Number>::max() - b) ||
        (b < 0 && a < std::numeric_limits<Number>::min() - b)) {
        throw std::overflow_error("Report total is out of range");
    }
    return a + b;
}

// Round to the nearest integer, resolving exact halves towards the even value.
inline Number rounded_divide(Number n, Number d) {
    if (d <= 0) {
        throw std::invalid_argument("Divisor must be positive");
    }
    const auto q = n / d;
    const auto r = n < 0 ? -(n % d) : n % d;
    if (r > d - r || (r == d - r && q % 2 != 0)) {
        return q + (n < 0 ? -1 : 1);
    }
    return q;
}

inline std::optional<Number> load_percent(Number booked, Number working) {
    if (!working) {
        return std::nullopt;
    }
    if (booked < 0 || booked > std::numeric_limits<Number>::max() / 100) {
        throw std::invalid_argument("Invalid booked minutes");
    }
    return rounded_divide(booked * 100, working);
}

inline Ratio percent(Number part, Number whole) {
    if (!whole) {
        return std::nullopt;
    }
    return static_cast<double>(100.0L * part / whole);
}

struct Totals {
    Number records = 0;
    Number cents = 0;

    Totals& operator+=(const Totals& other) {
        records = checked_add(records, other.records);
        cents = checked_add(cents, other.cents);
        return *this;
    }

    std::optional<Number> average_cents() const {
        if (!records) {
            return std::nullopt;
        }
        return rounded_divide(cents, records);
    }

    Ratio change(Number previous) const {
        if (!previous) {
            return std::nullopt;
        }
        return static_cast<double>(100.0L * (static_cast<long double>(cents) - previous) / previous);
    }
};

using Breakdown = std::map<Label, Totals>;
using Ranked = std::vector<std::pair<Label, Totals>>;

inline Ranked most_booked(const Breakdown& groups, std::size_t limit) {
    Ranked result(groups.begin(), groups.end());
    const auto count = std::min(result.size(), limit);
    std::partial_sort(result.begin(), result.begin() + count, result.end(), [](const auto& a, const auto& b) {
        return a.second.records != b.second.records ? a.second.records > b.second.records : a.first < b.first;
    });
    result.resize(count);
    return result;
}

struct Location {
    Totals total;
    Breakdown services;
    std::map<Id, Number> booked_us;

    std::optional<Number> load(const MinutesByStaff& hours) const {
        Number busy = 0, capacity = 0;
        for (const auto& [staff, minutes] : hours) {
            if (minutes > 0) {
                capacity = checked_add(capacity, minutes);
                if (auto it = booked_us.find(staff); it != booked_us.end()) {
                    busy = checked_add(busy, it->second);
                }
            }
        }
        return load_percent(busy / 60'000'000, capacity);
    }
};

struct LocationResult {
    Id id;
    Totals total;
    Ratio share;
    Ratio change;
    std::optional<Number> load;
    std::optional<std::string> top_service;
};

struct LocationReport {
    std::vector<LocationResult> rows;
    std::optional<Number> average_load;
};

class Report {
public:
    void add(int day, std::optional<Id> location, const Label& staff, const Label& service,
             Number records, Number confirmed, Number cents, Number booked_us) {
        if (confirmed < 0 || confirmed > records || booked_us < 0) {
            throw std::invalid_argument("Invalid report row");
        }
        const Totals row{records, cents};
        total_ += row;
        confirmed_ = checked_add(confirmed_, confirmed);
        days_[day] += row;
        services_[service] += row;
        staff_[staff] += row;
        if (location) {
            auto& site = locations_[*location];
            site.total += row;
            site.services[service] += row;
            auto& booked = site.booked_us[staff.first];
            booked = checked_add(booked, booked_us);
        }
    }

    Totals total() const { return total_; }
    Ranked top_services() const { return most_booked(services_, 10); }
    Ranked top_staff() const { return most_booked(staff_, 10); }

    std::vector<Totals> daily(int first, int last) const {
        // A 366-day period starting after midnight can touch 367 dates.
        const auto days = static_cast<Number>(last) - first + 1;
        if (days < 1 || days > 367) {
            throw std::invalid_argument("Invalid report period");
        }
        std::vector<Totals> result(days);
        for (auto it = days_.lower_bound(first); it != days_.end() && it->first <= last; ++it) {
            result[it->first - first] = it->second;
        }
        return result;
    }

    std::vector<std::pair<std::string, Number>> statuses() const {
        std::vector<std::pair<std::string, Number>> result;
        if (total_.records > confirmed_) {
            result.emplace_back("pending", total_.records - confirmed_);
        }
        if (confirmed_) {
            result.emplace_back("confirmed", confirmed_);
        }
        return result;
    }

    std::vector<std::pair<Id, Totals>> managers(const std::map<Id, std::set<Id>>& assignments) const {
        std::vector<std::pair<Id, Totals>> result;
        for (const auto& [manager, ids] : assignments) {
            Totals sum;
            for (auto id : ids) {
                sum += location(id).total;
            }
            result.emplace_back(manager, sum);
        }
        std::sort(result.begin(), result.end(), [](const auto& a, const auto& b) {
            return a.second.cents != b.second.cents ? a.second.cents > b.second.cents : a.first < b.first;
        });
        return result;
    }

    LocationReport locations(const std::vector<Id>& ids, const Report& previous,
                             const std::map<Id, MinutesByStaff>& hours, const std::string& sort_by) const {
        LocationReport result;
        Number sum = 0, count = 0;
        for (auto id : ids) {
            const auto& site = location(id);
            const auto working = hours.find(id);
            auto load = working == hours.end() ? std::nullopt : site.load(working->second);
            if (load) {
                sum = checked_add(sum, *load);
                ++count;
            }
            auto best = most_booked(site.services, 1);
            std::optional<std::string> title;
            if (!best.empty()) {
                title = best.front().first.second;
            }
            result.rows.push_back({id, site.total, percent(site.total.cents, total_.cents),
                                   site.total.change(previous.location(id).total.cents), load, title});
        }
        if (count) {
            result.average_load = rounded_divide(sum, count);
        }
        const auto value = [&sort_by](const LocationResult& row) -> std::optional<Number> {
            if (sort_by == "load_pct") return row.load;
            if (sort_by == "records") return row.total.records;
            return row.total.cents;
        };
        std::sort(result.rows.begin(), result.rows.end(), [&](const auto& a, const auto& b) {
            // std::nullopt sorts below any known percentage, including zero.
            return value(a) != value(b) ? value(a) > value(b) : a.id < b.id;
        });
        return result;
    }

private:
    const Location& location(Id id) const {
        static const Location empty;
        const auto it = locations_.find(id);
        return it == locations_.end() ? empty : it->second;
    }

    Totals total_;
    Number confirmed_ = 0;
    std::map<int, Totals> days_;
    Breakdown services_;
    Breakdown staff_;
    std::map<Id, Location> locations_;
};

}  // namespace analytics
