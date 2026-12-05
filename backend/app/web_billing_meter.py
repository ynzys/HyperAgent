"""Shared billing boundary for metered professional services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from .web_identity import IdentityError, WebIdentityStore


_NATIVE_RATES = {
    "web_search": ("web_search_price_fen_per_1000_calls", 1000, "call"),
    "web_fetch": ("web_fetch_price_fen_per_1000_calls", 1000, "call"),
    "web_research": ("web_research_price_fen_per_call", 1, "call"),
    "audio": ("audio_price_fen_per_minute", 60_000, "millisecond"),
    "video": ("video_price_fen_per_100_frames", 100, "frame"),
    "ocr": ("ocr_price_fen_per_page", 1, "page"),
    "image_generation": ("image_generation_price_fen_per_image", 1, "image"),
    "video_generation": ("video_generation_price_fen_per_second", 1, "second"),
    "podcast_generation": ("podcast_generation_price_fen_per_minute", 60_000, "millisecond"),
}


@dataclass(frozen=True)
class ServiceReservation:
    id: str
    category: str
    unit: str
    input_price_fen_per_million: int = 0
    output_price_fen_per_million: int = 0

    @property
    def token_pricing_enabled(self) -> bool:
        return self.input_price_fen_per_million > 0 or self.output_price_fen_per_million > 0


class WebBillingMeter:
    """Reserve and settle professional-service usage for one hosted account."""

    def __init__(
        self,
        store: WebIdentityStore,
        account_id: str,
        *,
        parent_run_id: str | None = None,
        conversation_id: str | None = None,
    ) -> None:
        self.store = store
        self.account_id = account_id
        self.parent_run_id = parent_run_id
        self.conversation_id = conversation_id

    def reserve_native(
        self,
        category: str,
        estimated_quantity: int,
        *,
        provider: str | None,
        model: str | None,
    ) -> ServiceReservation:
        rate_config = _NATIVE_RATES.get(category)
        if rate_config is None:
            raise IdentityError(f"Unsupported billing service category: {category}")
        rate_key, denominator, unit = rate_config
        rate = self.store.billing_price_config()[rate_key]
        if rate <= 0:
            raise IdentityError(f"该专业服务尚未配置价格，当前无法调用：{category}")
        input_price, output_price = self.store.token_prices_fen_per_million()
        reservation_id = uuid.uuid4().hex
        self.store.reserve_service_quota(
            self.account_id,
            reservation_id=reservation_id,
            conversation_id=self.conversation_id,
            service_category=category,
            meter_unit=unit,
            estimated_quantity=estimated_quantity,
            native_rate_fen=rate,
            native_rate_denominator=denominator,
            input_price_fen_per_million=input_price,
            output_price_fen_per_million=output_price,
            provider=provider,
            model=model,
            parent_run_id=self.parent_run_id,
        )
        return ServiceReservation(reservation_id, category, unit, input_price, output_price)

    def reserve_tokens(
        self,
        category: str,
        estimated_input_tokens: int,
        estimated_output_tokens: int,
        *,
        provider: str | None,
        model: str | None,
    ) -> ServiceReservation:
        input_price, output_price = self.store.token_prices_fen_per_million()
        if input_price <= 0 and output_price <= 0:
            raise IdentityError("统一 Token 单价尚未配置，当前无法调用该专业服务")
        reservation_id = uuid.uuid4().hex
        self.store.reserve_service_quota(
            self.account_id,
            reservation_id=reservation_id,
            conversation_id=self.conversation_id,
            service_category=category,
            meter_unit="token",
            estimated_quantity=0,
            native_rate_fen=0,
            input_tokens=max(estimated_input_tokens, 0),
            output_tokens=max(estimated_output_tokens, 0),
            input_price_fen_per_million=input_price,
            output_price_fen_per_million=output_price,
            provider=provider,
            model=model,
            parent_run_id=self.parent_run_id,
        )
        return ServiceReservation(reservation_id, category, "token", input_price, output_price)

    def settle_native(self, reservation: ServiceReservation, quantity: int, *, note: str) -> bool:
        return self.store.settle_service_quota_reservation(
            reservation.id, quantity=quantity, usage_note=note,
        )

    def settle_tokens(
        self,
        reservation: ServiceReservation,
        input_tokens: int,
        output_tokens: int,
        *,
        note: str,
    ) -> bool:
        return self.store.settle_service_quota_reservation(
            reservation.id, quantity=0, input_tokens=input_tokens, output_tokens=output_tokens,
            usage_note=note, meter_unit="token",
        )

    def release(self, reservation: ServiceReservation) -> None:
        self.store.release_run_quota_reservation(reservation.id)


class RealtimeAudioBillingSession:
    """Reserve hosted audio usage in minute blocks and settle captured PCM duration."""

    SAMPLE_RATE = 16_000
    BYTES_PER_SAMPLE = 2
    RESERVATION_BLOCK_MS = 60_000

    def __init__(self, meter: WebBillingMeter, *, provider: str, model: str) -> None:
        self.meter = meter
        self.provider = provider
        self.model = model
        self.audio_bytes = 0
        self.reservations: list[ServiceReservation] = []

    def reserve_audio_bytes(self, byte_count: int) -> None:
        if byte_count <= 0:
            return
        next_audio_bytes = self.audio_bytes + byte_count
        duration_ms = self._duration_ms(next_audio_bytes)
        reserved_ms = len(self.reservations) * self.RESERVATION_BLOCK_MS
        while reserved_ms < duration_ms:
            reservation = self.meter.reserve_native(
                "audio", self.RESERVATION_BLOCK_MS,
                provider=self.provider, model=self.model,
            )
            self.reservations.append(reservation)
            reserved_ms += self.RESERVATION_BLOCK_MS
        self.audio_bytes = next_audio_bytes

    def settle(self) -> None:
        actual_duration_ms = self._duration_ms(self.audio_bytes)
        settled_duration_ms = 0
        reservations, self.reservations = self.reservations, []
        for index, reservation in enumerate(reservations):
            quantity = min(max(actual_duration_ms - settled_duration_ms, 0), self.RESERVATION_BLOCK_MS)
            try:
                if quantity:
                    self.meter.settle_native(
                        reservation, quantity, note="千问云实时语音识别用量",
                    )
                    settled_duration_ms += quantity
                else:
                    self.meter.release(reservation)
            except Exception:
                for pending in reservations[index:]:
                    self.meter.release(pending)
                raise

    @classmethod
    def _duration_ms(cls, audio_bytes: int) -> int:
        bytes_per_second = cls.SAMPLE_RATE * cls.BYTES_PER_SAMPLE
        return (audio_bytes * 1000 + bytes_per_second - 1) // bytes_per_second
