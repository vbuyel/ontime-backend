#include <cstddef>
#include <optional>
#include <string>
#include <unordered_set>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>

namespace py = pybind11;

namespace {

using Index = std::size_t;

struct Instruction {
    std::string path;
    py::dict step;
    bool has_branch;
    std::optional<Index> sibling;
};

// A frame tracks one list of siblings. The parent identifies the enclosing "then" step.
struct Frame {
    py::list steps;
    std::optional<Index> parent;
    Index position = 0;
    std::optional<Index> previous = std::nullopt;
};

class WorkflowPlan {
public:
    explicit WorkflowPlan(const py::list& root) {
        const py::str then_key("then");
        std::vector<Frame> stack{{root, std::nullopt}};
        std::unordered_set<PyObject*> active{root.ptr()};

        // Preorder keeps the numeric offsets already stored in waiting and failed runs.
        while (!stack.empty()) {
            auto& frame = stack.back();
            if (frame.position == frame.steps.size()) {
                active.erase(frame.steps.ptr());
                stack.pop_back();
                continue;
            }

            const auto position = frame.position++;
            const py::object item = frame.steps[position];
            if (!py::isinstance<py::dict>(item)) {
                throw py::type_error("Each workflow step must be a dictionary");
            }
            const auto step = py::reinterpret_borrow<py::dict>(item);
            const py::object children = step.contains(then_key) ? py::object(step[then_key]) : py::none();
            if (!children.is_none() && !py::isinstance<py::list>(children)) {
                throw py::type_error("A workflow branch must be a list");
            }

            const Index index = instructions_.size();
            if (frame.previous) {
                instructions_[*frame.previous].sibling = index;
            }
            frame.previous = index;
            std::string path = std::to_string(position);
            if (frame.parent) {
                path = instructions_[*frame.parent].path + ".then." + path;
            }
            const bool has_branch = !children.is_none() && py::len(children) != 0;
            instructions_.push_back({std::move(path), step, has_branch, std::nullopt});
            if (has_branch) {
                if (!active.insert(children.ptr()).second) {
                    throw py::value_error("Cyclic workflow branch");
                }
                stack.push_back({py::reinterpret_borrow<py::list>(children), index});
            }
        }
    }

    Index size() const { return instructions_.size(); }

    py::tuple at(Index index) const {
        const auto& entry = instructions_.at(index);
        return py::make_tuple(entry.path, entry.step);
    }

    Index following(Index index, bool into_branch) const {
        const auto& entry = instructions_.at(index);
        if (into_branch) {
            return entry.has_branch ? index + 1 : size();
        }
        // Finishing a branch ends the run, even if its parent has another sibling.
        return entry.sibling.value_or(size());
    }

private:
    std::vector<Instruction> instructions_;
};

}  // namespace

PYBIND11_MODULE(_workflow, module) {
    py::class_<WorkflowPlan>(module, "WorkflowPlan")
        .def(py::init<const py::list&>())
        .def("__len__", &WorkflowPlan::size)
        .def("__getitem__", &WorkflowPlan::at)
        .def("following", &WorkflowPlan::following, py::arg("index"), py::arg("into_branch") = false);
}
