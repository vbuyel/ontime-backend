#include "calendar_export.hpp"

#include <cassert>

int main() {
    using namespace scheduling;
    const std::vector<std::pair<std::string, bool>> current{
        {"future", true}, {"expired", false}, {"absent", true}, {"past", false},
        {"identical", true}, {"edited", true}, {"deleted", true}, {"changed", true},
    };
    const std::vector<SavedEvent> saved{
        {"gone", true, RemoteState::unchanged},
        {"absent", true, RemoteState::unseen},
        {"past", true, RemoteState::unseen},
        {"identical", true, RemoteState::unchanged},
        {"edited", true, RemoteState::modified},
        {"deleted", true, RemoteState::deleted},
        {"changed", false, RemoteState::unchanged},
    };
    ExportPlan expected{
        {"gone", ExportAction::remove}, {"future", ExportAction::create}, {"edited", ExportAction::update},
        {"deleted", ExportAction::replace}, {"changed", ExportAction::update},
    };
    assert(plan_exports(current, saved, false) == expected);
    expected.insert(expected.begin() + 2, {"absent", ExportAction::replace});
    assert(plan_exports(current, saved, true) == expected);
    assert(plan_exports({}, {}, true).empty());
}
