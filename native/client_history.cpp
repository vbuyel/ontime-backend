#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string_view>
#include <tuple>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using Id = std::int64_t;
using Tick = std::int64_t;
using Cents = std::int64_t;
using Visit = std::tuple<Id, Tick, Tick, bool, Cents>;

struct History {
    // Indices refer to the original query rows, including after sorting.
    std::vector<std::pair<std::size_t, std::string_view>> items;
    std::size_t visits_count = 0;
    Cents revenue_cents = 0;
    std::optional<std::size_t> last_visit_index;
};

History summarize(const std::vector<Visit>& visits, Tick now) {
    History result;
    result.items.reserve(visits.size());
    Tick latest_end = 0;
    for (std::size_t i = 0; i < visits.size(); ++i) {
        const auto& [id, start, end, confirmed, price] = visits[i];
        if (!confirmed) {
            result.items.emplace_back(i, "pending");
        } else if (end > now) {
            result.items.emplace_back(i, "confirmed");
        } else {
            result.items.emplace_back(i, "done");
            ++result.visits_count;
            if (price < 0 || price > std::numeric_limits<Cents>::max() - result.revenue_cents) {
                throw std::overflow_error("Client revenue outside supported range");
            }
            result.revenue_cents += price;
            // A longer visit can finish later even though it started earlier.
            if (!result.last_visit_index || end > latest_end) {
                result.last_visit_index = i;
                latest_end = end;
            }
        }
    }

    const auto key = [&visits](std::size_t index) {
        const auto& [id, start, end, confirmed, price] = visits[index];
        return std::tie(start, id);
    };
    std::sort(result.items.begin(), result.items.end(), [&](const auto& a, const auto& b) {
        return key(a.first) > key(b.first);
    });
    return result;
}

}  // namespace

PYBIND11_MODULE(_client_history, module) {
    namespace py = pybind11;
    py::class_<History>(module, "History")
        .def_readonly("items", &History::items)
        .def_readonly("visits_count", &History::visits_count)
        .def_readonly("revenue_cents", &History::revenue_cents)
        .def_readonly("last_visit_index", &History::last_visit_index);
    module.def("summarize", &summarize, py::arg("visits"), py::arg("now"),
               py::call_guard<py::gil_scoped_release>());
}
