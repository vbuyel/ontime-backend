#include "analytics.hpp"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

namespace py = pybind11;

PYBIND11_MODULE(_analytics, module) {
    using namespace analytics;

    const auto decimal = py::module_::import("decimal").attr("Decimal");
    const auto money = [decimal](Number cents) { return decimal(cents).attr("scaleb")(-2); };
    const auto round = py::module_::import("builtins").attr("round");
    const auto percentage = [round](Ratio value) -> py::object {
        return value ? round(*value, 1) : py::none();
    };

    module.def("load_percent", &load_percent);
    py::class_<Totals>(module, "Totals")
        .def(py::init([](Number records, Number cents) { return Totals{records, cents}; }))
        .def_readonly("records", &Totals::records)
        .def_property_readonly("revenue", [money](Totals value) { return money(value.cents); })
        .def_property_readonly("average_check", [money](Totals value) -> py::object {
            auto average = value.average_cents();
            return average ? money(*average) : py::none();
        })
        .def("change", [percentage](Totals value, Number previous) { return percentage(value.change(previous)); });

    py::class_<LocationResult>(module, "LocationResult")
        .def_readonly("id", &LocationResult::id)
        .def_readonly("total", &LocationResult::total)
        .def_readonly("load", &LocationResult::load)
        .def_readonly("top_service", &LocationResult::top_service)
        .def_property_readonly("share", [percentage](const LocationResult& row) { return percentage(row.share); })
        .def_property_readonly("change", [percentage](const LocationResult& row) { return percentage(row.change); });
    py::class_<LocationReport>(module, "LocationReport")
        .def_readonly("rows", &LocationReport::rows)
        .def_readonly("average_load", &LocationReport::average_load);

    py::class_<Report>(module, "Report")
        .def(py::init<>())
        .def("add", &Report::add)
        .def_property_readonly("total", &Report::total)
        .def("top_services", &Report::top_services)
        .def("top_staff", &Report::top_staff)
        .def("daily", &Report::daily)
        .def("statuses", [percentage](const Report& report) {
            py::list result;
            for (const auto& [status, count] : report.statuses()) {
                result.append(py::make_tuple(status, count, percentage(percent(count, report.total().records))));
            }
            return result;
        })
        .def("managers", &Report::managers)
        .def("locations", &Report::locations);
}
