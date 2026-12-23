#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <stdexcept>
#include <unordered_set>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using Id = std::int64_t;
using Ids = std::vector<Id>;
using Position = std::optional<int>;
using Row = std::pair<Id, Position>;
using Index = std::size_t;
using Group = std::pair<Index, std::vector<Index>>;
using Page = std::pair<std::vector<Group>, std::optional<Id>>;

// The database has already restricted the allowed IDs by owner, type and location.
std::optional<Ids> select_ids(const Ids& requested, const std::unordered_set<Id>& allowed) {
    std::unordered_set<Id> seen;
    Ids selected;
    for (Id id : requested) {
        if (!allowed.count(id)) {
            return std::nullopt;
        }
        if (seen.insert(id).second) {
            selected.push_back(id);
        }
    }
    return selected;
}

struct Collection {
    Index parent;
    std::vector<Index> children;

    explicit Collection(Index first) : parent(first) {}

    void order(const std::vector<Row>& rows) {
        // Hidden or deleted posts leave gaps in the saved positions.
        std::stable_sort(children.begin(), children.end(), [&rows](Index a, Index b) {
            return rows[a].second < rows[b].second;
        });
    }
};

// A SQL row describes one link, not one post. Page boundaries must keep a gallery intact.
Page layout(const std::vector<Row>& rows, std::optional<Index> limit) {
    if (limit == 0) {
        throw std::invalid_argument("Page size must be positive");
    }
    std::map<Id, Collection, std::greater<Id>> collections;
    for (Index i = 0; i < rows.size(); ++i) {
        const auto& [id, position] = rows[i];
        auto entry = collections.try_emplace(id, i).first;
        // A left join returns one row with a null position for a post with no media.
        if (position) {
            entry->second.children.push_back(i);
        }
    }

    const Index count = std::min(limit.value_or(collections.size()), collections.size());
    Page result;
    result.first.reserve(count);
    for (auto& [id, collection] : collections) {
        collection.order(rows);
        result.first.emplace_back(collection.parent, std::move(collection.children));
        if (result.first.size() == count) {
            if (count < collections.size()) {
                result.second = id;
            }
            break;
        }
    }
    return result;
}

}  // namespace

PYBIND11_MODULE(_profile_gallery, module) {
    namespace py = pybind11;
    module.def("select_ids", &select_ids, py::arg("requested"), py::arg("allowed"),
               py::call_guard<py::gil_scoped_release>());
    module.def("layout", &layout, py::arg("rows"), py::arg("limit") = py::none(),
               py::call_guard<py::gil_scoped_release>());
}
