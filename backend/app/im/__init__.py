"""Application-layer IM contracts and ephemeral coordination state."""

from .bindings import BindingRegistry, BindingWizardRegistry
from .approval_interactions import ApprovalInteractionRegistry, approval_card_payload, approval_resolved_card_payload, parse_feishu_card_callback
from .contracts import ImBinding, ImBindingSnapshot, ImEndpoint, ImStatusEvent
from .gateway import ConversationIngress, FakeImTransport, ImGateway, ImTransport
from .status import ImStatusHub

__all__ = [
    "BindingRegistry",
    "BindingWizardRegistry",
    "ApprovalInteractionRegistry",
    "ConversationIngress",
    "FakeImTransport",
    "ImBinding",
    "ImBindingSnapshot",
    "ImEndpoint",
    "ImGateway",
    "ImStatusEvent",
    "ImStatusHub",
    "ImTransport",
    "approval_card_payload",
    "approval_resolved_card_payload",
    "parse_feishu_card_callback",
]
