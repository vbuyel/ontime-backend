#include <array>
#include <cstddef>
#include <map>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace py = pybind11;

namespace {

// Missing and explicit null are distinct when a recipient overrides a field.
py::object lookup(py::handle mapping, py::handle key) {
    auto* value = PyDict_GetItemWithError(mapping.ptr(), key.ptr());
    if (!value && PyErr_Occurred()) {
        throw py::error_already_set();
    }
    return py::reinterpret_borrow<py::object>(value);
}

class Field {
public:
    explicit Field(const py::str& path) {
        for (auto part : path.attr("split")(".")) {
            keys_.push_back(py::reinterpret_borrow<py::str>(part));
        }
    }

    py::object read(const py::dict& variables) const {
        py::object value = variables;
        for (const auto& key : keys_) {
            if (!PyDict_Check(value.ptr())) {
                return py::none();
            }
            if (PyDict_CheckExact(value.ptr())) {
                value = lookup(value, key);
                if (!value) {
                    return py::none();
                }
            } else {
                value = value.attr("get")(key);
            }
        }
        return value;
    }

    bool test(const py::dict& variables, const std::string& op, const py::str& expected) const {
        const auto actual = read(variables);
        if (op == "empty" || op == "filled") {
            const bool missing = actual.is_none() || actual.equal(py::str(""));
            return op == "empty" ? missing : !missing;
        }
        if (op == "equals" || op == "not_equals") {
            const bool same = py::str(actual).equal(expected);
            return op == "equals" ? same : !same;
        }
        if (op == "contains") {
            // Keep Python's Unicode lowercase rules and its treatment of falsy values.
            const auto text = py::bool_(actual) ? py::str(actual) : py::str("");
            return text.attr("lower")().contains(expected.attr("lower")());
        }
        throw py::value_error("Unknown workflow condition");
    }

private:
    std::vector<py::str> keys_;
};

using Index = std::size_t;

struct Access {
    Index parent;
    py::str key;
};

struct Part {
    // Slot 0 is the root dictionary, so only literals have no field.
    Index field;
    py::str literal;
};

// A plan contains only template literals and paths. Values belong to one render.
class MessagePlan {
public:
    MessagePlan(std::vector<Access> fields, std::vector<Part> parts)
        : fields_(std::move(fields)), parts_(std::move(parts)) {}

    py::object render(const py::dict& variables, const py::dict& extra) const {
        if (!PyDict_CheckExact(variables.ptr()) || !PyDict_CheckExact(extra.ptr())) {
            return py::none();
        }
        std::vector<py::object> values;
        values.reserve(fields_.size() + 1);
        values.push_back(variables);
        for (const auto& field : fields_) {
            const auto& parent = values[field.parent];
            if (!PyDict_CheckExact(parent.ptr())) {
                return py::none();
            }
            py::object value;
            if (field.parent == 0 && !extra.empty()) {
                value = lookup(extra, field.key);
            }
            if (!value) {
                value = lookup(parent, field.key);
            }
            if (!value) {
                // StrictUndefined and missing globals must be resolved by Jinja.
                return py::none();
            }
            values.push_back(std::move(value));
        }

        py::list text;
        for (const auto& part : parts_) {
            if (!part.field) {
                text.append(part.literal);
                continue;
            }
            const auto& value = values[part.field];
            if (PyUnicode_CheckExact(value.ptr())) {
                text.append(value);
            } else if (value.is_none() || PyBool_Check(value.ptr()) ||
                       PyLong_CheckExact(value.ptr()) || PyFloat_CheckExact(value.ptr())) {
                text.append(py::str(value));
            } else {
                return py::none();
            }
        }
        return py::str("").attr("join")(text);
    }

private:
    std::vector<Access> fields_;
    std::vector<Part> parts_;
};

// Jinja parses the source, including comments and whitespace controls. Only
// literal text and dictionary field reads have a native representation.
class MessageCompiler {
public:
    std::optional<MessagePlan> compile(const py::object& tree) {
        for (auto block : tree.attr("body")) {
            if (!py::isinstance(block, output_)) {
                return std::nullopt;
            }
            for (auto item : block.attr("nodes")) {
                if (py::isinstance(item, literal_)) {
                    parts_.push_back({0, item.attr("data").cast<py::str>()});
                    continue;
                }
                const auto index = field(py::reinterpret_borrow<py::object>(item));
                if (!index) {
                    return std::nullopt;
                }
                parts_.push_back({*index, py::str("")});
            }
        }
        return MessagePlan(std::move(fields_), std::move(parts_));
    }

private:
    std::optional<Index> field(py::object node) {
        std::vector<py::str> keys;
        while (py::isinstance(node, attribute_)) {
            auto key = node.attr("attr").cast<py::str>();
            // Attribute access has priority over dictionary keys in Jinja.
            // Leave all such lookups, including private names, to the sandbox.
            if (key.attr("startswith")("_").cast<bool>() || py::hasattr(dict_type_, key)) {
                return std::nullopt;
            }
            keys.push_back(std::move(key));
            node = node.attr("node");
        }
        if (!py::isinstance(node, name_)) {
            return std::nullopt;
        }
        auto root = node.attr("name").cast<py::str>();
        if (root.equal(py::str("self")) || root.attr("startswith")("_").cast<bool>()) {
            return std::nullopt;
        }
        keys.push_back(std::move(root));

        // Intern shared prefixes, e.g. client.name and client.phone read client once.
        Index parent = 0;
        for (auto it = keys.rbegin(); it != keys.rend(); ++it) {
            const auto edge = std::make_pair(parent, it->cast<std::string>());
            auto [entry, fresh] = paths_.try_emplace(edge, fields_.size() + 1);
            if (fresh) {
                fields_.push_back({parent, *it});
            }
            parent = entry->second;
        }
        return parent;
    }

    const py::module_ nodes_ = py::module_::import("jinja2.nodes");
    const py::object output_ = nodes_.attr("Output");
    const py::object literal_ = nodes_.attr("TemplateData");
    const py::object attribute_ = nodes_.attr("Getattr");
    const py::object name_ = nodes_.attr("Name");
    const py::object dict_type_ = py::type::of(py::dict());
    std::map<std::pair<Index, std::string>, Index> paths_;
    std::vector<Access> fields_;
    std::vector<Part> parts_;
};

class Broadcast {
public:
    // A tick can arrive at any second within the chosen local minute.
    static std::optional<Broadcast> scheduled(const py::object& local, const std::string& weekday,
                                              const std::string& time) {
        static constexpr std::array<const char*, 7> weekdays{
            "mon", "tue", "wed", "thu", "fri", "sat", "sun"
        };
        if (weekday != "daily" && weekday != weekdays.at(local.attr("weekday")().cast<Index>())) {
            return std::nullopt;
        }
        if (local.attr("strftime")("%H:%M").cast<std::string>() != time) {
            return std::nullopt;
        }
        auto stamp = local.attr("strftime")("%Y-%m-%d %H:%M").cast<std::string>();
        return Broadcast("schedule:" + stamp + ":");
    }

    static std::optional<Broadcast> inactive(const py::object& local) {
        if (local.attr("hour").cast<int>() != 11 || local.attr("minute").cast<int>() != 0) {
            return std::nullopt;
        }
        return Broadcast(std::nullopt);
    }

    // SQL supplies eligible contacts in audience order. Only the stored key
    // determines whether a repeated tick starts another workflow run.
    py::list fires(const py::iterable& contacts, const py::object& fire_type) const {
        using namespace pybind11::literals;
        py::list result;
        for (auto row : contacts) {
            const auto values = py::cast<py::tuple>(row);
            if (values.size() != (prefix_ ? 3u : 4u)) {
                throw py::value_error("Invalid broadcast contact");
            }
            const auto phone = values[1].cast<std::string>();
            const auto key = prefix_ ? *prefix_ + phone
                                     : "inactive:" + phone + ":" + values[3].cast<std::string>();
            py::dict client("name"_a = values[0], "phone"_a = values[1], "email"_a = values[2]);
            result.append(fire_type(py::dict("client"_a = client), key));
        }
        return result;
    }

private:
    explicit Broadcast(std::optional<std::string> prefix) : prefix_(std::move(prefix)) {}
    std::optional<std::string> prefix_;
};

}  // namespace

PYBIND11_MODULE(_messages, module) {
    py::class_<Field>(module, "Field")
        .def(py::init<const py::str&>())
        .def("read", &Field::read)
        .def("test", &Field::test);

    py::class_<MessagePlan>(module, "MessagePlan")
        .def_static("compile", [](const py::object& tree) { return MessageCompiler().compile(tree); })
        .def("render", &MessagePlan::render);

    py::class_<Broadcast>(module, "Broadcast")
        .def_static("scheduled", &Broadcast::scheduled)
        .def_static("inactive", &Broadcast::inactive)
        .def("fires", &Broadcast::fires);
}
