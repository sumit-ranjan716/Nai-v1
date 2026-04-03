import logging

from fastapi import FastAPI

from app.api.v1.routes import webhook

logging.basicConfig(level=logging.INFO)

app = FastAPI(
    title="NyayaMitra AI",
    description="WhatsApp legal assistant for India — Phase 1 webhook API",
    version="0.1.0",
)

app.include_router(webhook.router, prefix="/api/v1")
