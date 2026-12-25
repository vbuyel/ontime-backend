#include <cstdint>
#include <optional>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace {

using Bounds = std::pair<std::int64_t, std::int64_t>;
using Change = std::pair<std::string, std::optional<Bounds>>;
using SavedSlots = std::unordered_map<std::string, Bounds>;

struct ImportPlan {
    std::vector<std::string> remove;
    std::vector<std::string> write;
};

// The provider has already collapsed repeated changes to the last one per event.
ImportPlan plan_import(const std::vector<Change>& changes, SavedSlots saved, bool full) {
    ImportPlan plan;
    for (const auto& [id, interval] : changes) {
        const auto previous = saved.find(id);
        if (!interval || interval->first >= interval->second) {
            if (previous != saved.end()) {
                plan.remove.push_back(id);
            }
        } else if (previous == saved.end() || previous->second != *interval) {
            plan.write.push_back(id);
        }

        if (previous != saved.end()) {
            saved.erase(previous);
        }
    }

    // Only a complete snapshot treats omitted events as cancellations.
    if (full) {
        for (const auto& entry : saved) {
            plan.remove.push_back(entry.first);
        }
    }
    return plan;
}

}  // namespace

PYBIND11_MODULE(_calendar_import, module) {
    namespace py = pybind11;
    py::class_<ImportPlan>(module, "ImportPlan")
        .def_readonly("remove", &ImportPlan::remove)
        .def_readonly("write", &ImportPlan::write);

    module.def("plan_import", &plan_import, py::arg("changes"), py::arg("saved"), py::kw_only(), py::arg("full"),
               py::call_guard<py::gil_scoped_release>());
}
