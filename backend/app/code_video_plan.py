from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class PlanModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, strict=True, extra="forbid")


class Canvas(PlanModel):
    width: int = Field(ge=320, le=3840, multiple_of=2)
    height: int = Field(ge=240, le=3840, multiple_of=2)
    fps: Literal[24, 25, 30, 60] = 30


class TextElement(PlanModel):
    type: Literal["text", "caption"]
    text: str = Field(min_length=1, max_length=300)
    animation: Literal["none", "fade", "fade-up"] = "fade-up"


class ImageElement(PlanModel):
    type: Literal["image"]
    path: str = Field(min_length=1, max_length=500)
    alt: str = Field(default="", max_length=300)
    fit: Literal["contain", "cover"] = "contain"
    animation: Literal["none", "fade"] = "fade"

    @field_validator("path")
    @classmethod
    def safe_relative_image_path(cls, value: str) -> str:
        if value.startswith(("/", "\\")) or ":" in value or any(part in {"", ".", ".."} for part in value.replace("\\", "/").split("/")):
            raise ValueError("Image path must be a safe project-relative path")
        if not value.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            raise ValueError("Images must be PNG, JPEG or WebP")
        return value


class ShapeElement(PlanModel):
    type: Literal["shape"]
    shape: Literal["rectangle", "circle"] = "rectangle"
    color: str = Field(default="#3b82f6", pattern=r"^#[0-9a-fA-F]{6}$")
    width_percent: float = Field(default=60, gt=0, le=100)
    height_percent: float = Field(default=20, gt=0, le=100)
    animation: Literal["none", "fade"] = "fade"


class CardElement(PlanModel):
    type: Literal["card"]
    text: str = Field(min_length=1, max_length=180)
    color: str = Field(default="#243752", pattern=r"^#[0-9a-fA-F]{6}$")
    animation: Literal["none", "fade", "fade-up"] = "fade-up"


class ProgressElement(PlanModel):
    """Fill a track from left to right, starting at speech onset or shot start."""
    type: Literal["progress"]
    color: str = Field(default="#42D7B1", pattern=r"^#[0-9a-fA-F]{6}$")
    duration_ratio: float = Field(default=0.65, gt=0, le=1,
                                  description="Fraction of remaining shot time to fill. Larger is slower.")
    animation: Literal["fill"] = "fill"


VisualElement = Annotated[
    TextElement | ImageElement | ShapeElement | CardElement | ProgressElement, Field(discriminator="type")
]


class Scene(PlanModel):
    id: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")
    start: float = Field(ge=0)
    duration: float = Field(gt=0)
    purpose: str = ""
    transition: Literal["cut", "fade"] = "cut"
    transition_duration: float = Field(default=0.4, gt=0, le=2)
    elements: list[VisualElement] = Field(min_length=1, max_length=8)
    assets: list[str] = Field(default_factory=list, max_length=32)


class AudioTrack(PlanModel):
    path: str = Field(min_length=1, max_length=500)
    kind: Literal["music", "speech", "sound_effects"] = "music"
    start: float = Field(default=0, ge=0)
    duration: float | None = Field(default=None, gt=0, le=600)
    volume: float = Field(default=1, ge=0, le=1)
    scene_id: str | None = Field(default=None, pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")

    @field_validator("path")
    @classmethod
    def safe_relative_audio_path(cls, value: str) -> str:
        if value.startswith(("/", "\\")) or ":" in value or any(part in {"", ".", ".."} for part in value.replace("\\", "/").split("/")):
            raise ValueError("Audio path must be a safe project-relative path")
        if not value.lower().endswith((".mp3", ".wav")):
            raise ValueError("Video audio tracks must be MP3 or WAV files")
        return value


class VideoPlan(PlanModel):
    version: Literal[1]
    title: str = Field(min_length=1, max_length=200)
    canvas: Canvas
    duration: float = Field(gt=0, le=600)
    scenes: list[Scene] = Field(min_length=1, max_length=120)
    audio: list[AudioTrack] = Field(default_factory=list, max_length=121)

    @model_validator(mode="after")
    def check_timeline(self):
        end = 0.0
        ids = set()
        for scene in self.scenes:
            if scene.id.casefold() in ids:
                raise ValueError(f"Duplicate scene ID: {scene.id}")
            ids.add(scene.id.casefold())
            if abs(scene.start - end) > 1e-6 or scene.duration * self.canvas.fps < 1:
                raise ValueError(f"Scene {scene.id} must follow the preceding scene and last at least one frame")
            end = scene.start + scene.duration
        if abs(end - self.duration) > 1e-6:
            raise ValueError("Scene timeline must cover the full video duration")
        for track in self.audio:
            if track.start >= self.duration or (track.duration is not None and track.start + track.duration > self.duration + 1e-6):
                raise ValueError("Audio tracks must fit inside the video timeline")
            if track.scene_id is not None and track.scene_id.casefold() not in ids:
                raise ValueError(f"Unknown audio scene ID: {track.scene_id}")
            if track.scene_id:
                scene = next(s for s in self.scenes if s.id.casefold() == track.scene_id.casefold())
                if track.start < scene.start or track.duration is None or track.start + track.duration > scene.start + scene.duration + 1e-6:
                    raise ValueError(f"Audio must fit scene {scene.id}")
        return self
