from app.domain.workflows import actions, triggers
from app.domain.workflows.nodes import Node, TriggerNode

REGISTRY: dict[str, type[Node]] = {
    node.key: node
    for node in [
        triggers.RecordCreatedTrigger,
        triggers.RecordChangedTrigger,
        triggers.RecordCancelledTrigger,
        triggers.RecordConfirmedTrigger,
        triggers.RecordDeclinedTrigger,
        triggers.BeforeVisit,
        triggers.AfterVisit,
        triggers.SlotFreed,
        triggers.CalendarConflictTrigger,
        triggers.TelegramMessageTrigger,
        triggers.WebChatMessageTrigger,
        triggers.InactiveClients,
        triggers.Schedule,
        actions.SendTelegram,
        actions.SendEmail,
        actions.NotifyOwner,
        actions.RequestConfirmation,
        actions.NotifyWaitlist,
        actions.AiReply,
        actions.Condition,
        actions.Delay,
    ]
}
TRIGGERS: dict[str, type[TriggerNode]] = {key: node for key, node in REGISTRY.items() if issubclass(node, TriggerNode)}
