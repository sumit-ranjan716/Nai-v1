from enum import Enum


class ConvState(str, Enum):
    NEW = "new"
    ONBOARDING = "onboarding"
    ACTIVE_CHAT = "active_chat"


class OnboardingStep(str, Enum):
    GREETING = "greeting"
    AWAIT_LANG = "await_lang"
    NAME = "name"
