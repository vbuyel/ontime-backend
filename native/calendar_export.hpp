#pragma once

#include <optional>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace scheduling {

enum class RemoteState { unseen, deleted, unchanged, modified };
enum class ExportAction { remove, create, update, replace };

struct SavedEvent {
    std::string source;
    bool same_content;
    RemoteState remote;
};

using ExportPlan = std::vector<std::pair<std::string, ExportAction>>;

inline std::optional<ExportAction> export_action(const SavedEvent& saved, bool upcoming, bool full) {
    // A partial response omits unchanged events. A full response only covers upcoming events.
    if (saved.remote == RemoteState::deleted || (full && upcoming && saved.remote == RemoteState::unseen)) {
        return ExportAction::replace;
    }
    if (!saved.same_content || saved.remote == RemoteState::modified) {
        return ExportAction::update;
    }
    return std::nullopt;
}

inline ExportPlan plan_exports(const std::vector<std::pair<std::string, bool>>& current,
                               const std::vector<SavedEvent>& saved, bool full) {
    std::unordered_map<std::string, const SavedEvent*> sources;
    sources.reserve(current.size());
    for (const auto& event : current) {
        sources.emplace(event.first, nullptr);
    }

    // Preserve the order of API calls: obsolete exports first, then current platform events.
    ExportPlan plan;
    for (const auto& entry : saved) {
        auto source = sources.find(entry.source);
        if (source == sources.end()) {
            plan.emplace_back(entry.source, ExportAction::remove);
        } else {
            source->second = &entry;
        }
    }
    for (const auto& [key, upcoming] : current) {
        const auto* entry = sources.at(key);
        if (!entry) {
            if (upcoming) {
                plan.emplace_back(key, ExportAction::create);
            }
        } else if (auto action = export_action(*entry, upcoming, full)) {
            plan.emplace_back(key, *action);
        }
    }
    return plan;
}

}  // namespace scheduling
