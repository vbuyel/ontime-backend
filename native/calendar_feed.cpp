#include <optional>
#include <stdexcept>
#include <string>
#include <unordered_set>
#include <utility>
#include <vector>

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>
#include <datetime.h>

namespace py = pybind11;

namespace {

// A window is used for availability. A sync read must also carry deletions and
// may advance the stored cursor only after its last page has been processed.
enum class Mode { Window, Snapshot, Delta };

class Cursor {
public:
    using Token = std::optional<std::string>;

    Cursor(std::string start, Token end, Token sync)
        : lower_(std::move(start)), upper_(std::move(end)), sync_(std::move(sync)) {
        if (upper_ && sync_) {
            throw std::invalid_argument("A calendar window cannot use a sync token");
        }
        if (upper_) {
            mode_ = Mode::Window;
        } else {
            mode_ = sync_ && !sync_->empty() ? Mode::Delta : Mode::Snapshot;
        }
    }

    bool incremental() const { return mode_ == Mode::Delta; }
    bool window() const { return mode_ == Mode::Window; }
    bool snapshot() const { return mode_ == Mode::Snapshot; }

    py::dict query() const {
        require_open();
        using namespace pybind11::literals;
        py::dict params("singleEvents"_a = "true", "showDeleted"_a = "true", "maxResults"_a = "2500");
        if (incremental()) {
            params["syncToken"] = *sync_;
        } else {
            params["timeMin"] = lower_;
            if (window()) {
                params["timeMax"] = *upper_;
            }
        }
        if (page_) {
            params["pageToken"] = *page_;
        }
        return params;
    }

    void restart(std::string start) {
        require_open();
        if (!incremental()) {
            throw std::invalid_argument("Only an incremental calendar read can expire");
        }
        mode_ = Mode::Snapshot;
        lower_ = std::move(start);
        sync_.reset();
        page_.reset();
        seen_.clear();
    }

    bool advance(Token next_page, Token next_sync) {
        require_open();
        if (next_page) {
            if (next_sync || !seen_.insert(*next_page).second) {
                throw std::invalid_argument("Inconsistent Google Calendar pagination");
            }
            page_ = std::move(next_page);
            return false;
        }
        if (!window() && !next_sync) {
            throw std::invalid_argument("Missing final calendar sync token");
        }
        sync_ = std::move(next_sync);
        finished_ = true;
        return true;
    }

    void require_open() const {
        if (finished_) {
            throw std::logic_error("Calendar read already completed");
        }
    }

    std::string result_token() const {
        if (!finished_) {
            throw std::logic_error("Calendar read is incomplete");
        }
        return sync_.value_or("");
    }

private:
    Mode mode_;
    std::string lower_;
    Token upper_;
    Token sync_;
    Token page_;
    std::unordered_set<std::string> seen_;
    bool finished_ = false;
};

// Only JSON dictionaries are accepted. Borrowed values stay owned by the page
// for the duration of a read. No references to the original page are retained.
py::handle get(py::handle object, py::handle key) {
    if (!PyDict_Check(object.ptr())) {
        throw py::type_error("Expected a Google Calendar object");
    }
    auto* value = PyDict_GetItemWithError(object.ptr(), key.ptr());
    if (!value && PyErr_Occurred()) {
        throw py::error_already_set();
    }
    return value;
}

py::handle required(py::handle object, const py::str& key) {
    auto value = get(object, key);
    if (!value || value.is_none()) {
        throw py::value_error("Missing Google Calendar field: " + key.cast<std::string>());
    }
    return value;
}

py::handle text(py::handle value) {
    if (!PyUnicode_Check(value.ptr())) {
        throw py::type_error("Expected a calendar string");
    }
    return value;
}

Cursor::Token token(py::handle page, const char* name) {
    auto value = get(page, py::str(name));
    if (!value) {
        return std::nullopt;
    }
    auto result = text(value).cast<std::string>();
    if (result.empty()) {
        throw py::value_error("Empty Google Calendar token");
    }
    return result;
}

class EventDecoder {
public:
    EventDecoder(py::object event_type, py::object default_zone)
        : event_type_(std::move(event_type)), default_zone_(std::move(default_zone)) {}

    void begin_page(py::handle page) {
        const auto zone = get(page, time_zone_);
        zones_.clear();
        page_zone_ = zone && !zone.is_none() && py::len(text(zone)) ? lookup_zone(zone) : default_zone_;
        // The same all-day date on two pages can refer to different local midnights.
        midnights_.clear();
    }

    py::object decode(py::handle item) {
        const auto status = get(item, status_);
        const auto transparency = get(item, transparency_);
        if ((status && status.equal(cancelled_)) || (transparency && transparency.equal(transparent_))) {
            return py::none();
        }
        const auto summary = get(item, summary_);
        auto start = moment(required(item, start_));
        auto end = moment(required(item, end_));
        return event_type_(summary ? text(summary) : py::handle(empty_), start, end);
    }

private:
    py::object lookup_zone(py::handle name) {
        if (auto match = get(zones_, text(name))) {
            return py::reinterpret_borrow<py::object>(match);
        }
        auto zone = zone_info_(name);
        zones_[name] = zone;
        return zone;
    }

    // Attach the calendar's zone to a local wall time, without converting
    // through the server's local timezone or losing fractional seconds.
    static py::object local_time(py::handle value, py::handle zone) {
        auto* dt = value.ptr();
        auto* result = PyDateTimeAPI->DateTime_FromDateAndTime(
            PyDateTime_GET_YEAR(dt), PyDateTime_GET_MONTH(dt), PyDateTime_GET_DAY(dt),
            PyDateTime_DATE_GET_HOUR(dt), PyDateTime_DATE_GET_MINUTE(dt),
            PyDateTime_DATE_GET_SECOND(dt), PyDateTime_DATE_GET_MICROSECOND(dt),
            zone.ptr(), PyDateTimeAPI->DateTimeType);
        if (!result) {
            throw py::error_already_set();
        }
        return py::reinterpret_steal<py::object>(result);
    }

    py::object moment(py::handle value) {
        if (auto timestamp = get(value, date_time_)) {
            auto parsed = parse_time_(text(timestamp));
            // An explicit numeric offset is authoritative, also during a DST fold.
            if (!PyDateTime_Check(parsed.ptr())) {
                throw py::type_error("Expected a calendar timestamp");
            }
            if (PyDateTime_DATE_GET_TZINFO(parsed.ptr()) != Py_None) {
                return parsed;
            }
            const auto zone = get(value, time_zone_);
            return local_time(parsed, zone ? lookup_zone(zone) : page_zone_);
        }

        // All-day dates use the calendar's zone; the end date is exclusive.
        const auto day = text(required(value, date_));
        if (auto cached = get(midnights_, day)) {
            return py::reinterpret_borrow<py::object>(cached);
        }
        auto midnight = combine_(parse_date_(day), midnight_, page_zone_);
        midnights_[day] = midnight;
        return midnight;
    }

    py::object event_type_;
    py::object default_zone_;
    py::object page_zone_;
    py::dict zones_;
    py::dict midnights_;
    const py::module_ dates_ = py::module_::import("datetime");
    const py::object zone_info_ = py::module_::import("zoneinfo").attr("ZoneInfo");
    const py::object parse_time_ = dates_.attr("datetime").attr("fromisoformat");
    const py::object parse_date_ = dates_.attr("date").attr("fromisoformat");
    const py::object combine_ = dates_.attr("datetime").attr("combine");
    const py::object midnight_ = dates_.attr("time")();
    const py::str date_time_{"dateTime"}, date_{"date"}, time_zone_{"timeZone"};
    const py::str status_{"status"}, transparency_{"transparency"}, cancelled_{"cancelled"};
    const py::str transparent_{"transparent"}, summary_{"summary"}, empty_{""};
    const py::str start_{"start"}, end_{"end"};
};

class EventFeed {
public:
    EventFeed(py::object event_type, py::object default_zone, std::string start,
              Cursor::Token end, Cursor::Token sync)
        : cursor_(std::move(start), std::move(end), std::move(sync)),
          decoder_(std::move(event_type), std::move(default_zone)) {}

    py::dict query() const { return cursor_.query(); }
    bool incremental() const { return cursor_.incremental(); }

    void restart(std::string start) {
        // A 410 may arrive after several valid pages. None belong to the replacement snapshot.
        cursor_.restart(std::move(start));
        changes_.clear();
    }

    py::object accept(const py::object& page) {
        cursor_.require_open();
        decoder_.begin_page(page);
        auto items = get(page, items_);
        if (items) {
            if (!py::isinstance<py::list>(items)) {
                throw py::type_error("Expected a list of calendar events");
            }
            for (auto item : py::reinterpret_borrow<py::list>(items)) {
                const auto id = text(required(item, id_));
                if (!py::len(id)) {
                    throw py::value_error("Empty Google Calendar event ID");
                }
                // Updating an ID keeps its first position. Calendar sync applies
                // moves and cancellations in that order, using the final payload.
                changes_[id] = decoder_.decode(item);
            }
        }
        if (!cursor_.advance(token(page, "nextPageToken"), token(page, "nextSyncToken"))) {
            return py::none();
        }
        if (cursor_.window()) {
            remove_tombstones();
        }
        return py::make_tuple(changes_, cursor_.result_token(), cursor_.snapshot());
    }

private:
    void remove_tombstones() {
        std::vector<py::handle> removed;
        for (auto pair : changes_) {
            if (pair.second.is_none()) {
                removed.push_back(pair.first);
            }
        }
        for (auto id : removed) {
            if (PyDict_DelItem(changes_.ptr(), id.ptr()) < 0) {
                throw py::error_already_set();
            }
        }
    }

    Cursor cursor_;
    EventDecoder decoder_;
    py::dict changes_;
    const py::str items_{"items"}, id_{"id"};
};

}  // namespace

PYBIND11_MODULE(_calendar_feed, module) {
    PyDateTime_IMPORT;
    if (!PyDateTimeAPI) {
        throw py::error_already_set();
    }
    py::class_<EventFeed>(module, "EventFeed")
        .def(py::init<py::object, py::object, std::string, Cursor::Token, Cursor::Token>(),
             py::arg("event_type"), py::arg("default_zone"), py::kw_only(),
             py::arg("start"), py::arg("end") = py::none(), py::arg("sync_token") = py::none())
        .def_property_readonly("incremental", &EventFeed::incremental)
        .def("query", &EventFeed::query)
        .def("restart", &EventFeed::restart)
        .def("accept", &EventFeed::accept);
}
