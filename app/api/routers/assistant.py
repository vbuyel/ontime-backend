import asyncio
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from app.api.deps import AssistantDep, EngineDep, SpeechDep, UsageDep, WorkflowsDep
from app.api.routers.public import PublicOrg
from app.api.schemas import ChatIn, ChatOut, ChatTurn
from app.domain.errors import AssistantUnavailable, DomainError, QuotaExhausted
from app.domain.events import WebChatMessage

NOT_HEARD = "Не расслышала, повторите, пожалуйста."
VOICE_UNAVAILABLE = "Голосовой помощник временно недоступен"

router = APIRouter(prefix="/public")
ws_router = APIRouter()


@router.post("/{slug}/assistant/chat")
def chat(body: ChatIn, org: PublicOrg, engine: EngineDep, workflows: WorkflowsDep, assistant: AssistantDep) -> ChatOut:
    """Answered by the organization's «Сообщение в веб-чате» workflows; with none published, by the AI directly."""
    history = [turn.model_dump() for turn in body.history]
    if workflows.published(org, "web_chat_message"):
        reply = engine.answer(WebChatMessage(org.id, history, body.text))
    else:
        reply = assistant.reply(org, history, body.text)
    if reply is None:
        raise AssistantUnavailable
    turns = [ChatTurn(role="user", content=body.text), ChatTurn(role="assistant", content=reply)]
    return ChatOut(reply=reply, history=[*body.history, *turns])


@ws_router.websocket("/ws/public/{slug}/voice")
async def voice(ws: WebSocket, org: PublicOrg, assistant: AssistantDep, usage: UsageDep, speech: SpeechDep) -> None:
    """Push-to-talk: one binary audio message per utterance → JSON `{user, reply}` (or `{error}`) + audio bytes.
    Wall-clock time counts against today's free minutes; the socket closes with 4002 when the minutes run out."""
    await ws.accept()
    try:
        stt, tts = await run_in_threadpool(speech)
    except Exception:
        logging.exception("Speech models failed to load")
        await ws.close(4000, VOICE_UNAVAILABLE)
        return
    try:
        ai_session = usage.start(org, "voice")
    except DomainError as error:
        await ws.close(4002 if isinstance(error, QuotaExhausted) else 4000, str(error))
        return
    deadline = time.monotonic() + usage.remaining_seconds(org)
    started = time.monotonic()
    history: list[dict[str, str]] = []
    try:
        while True:
            audio = await asyncio.wait_for(ws.receive_bytes(), deadline - time.monotonic())
            text = await run_in_threadpool(stt.transcribe, audio)
            if not text:
                await ws.send_json({"error": NOT_HEARD})
                continue
            try:
                reply = await run_in_threadpool(assistant.reply, org, history, text)
            except DomainError as error:
                await ws.send_json({"error": str(error)})
                continue
            history += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
            await ws.send_json({"user": text, "reply": reply})
            try:
                speech_audio = await run_in_threadpool(tts.synthesize, reply)
            except Exception:  # the TTS service is remote; the transcript above still answers the caller
                logging.exception("Speech synthesis failed")
                continue
            await ws.send_bytes(speech_audio)
    except TimeoutError:
        await ws.close(4002, QuotaExhausted.message)
    except WebSocketDisconnect:
        pass
    finally:
        usage.finish(ai_session.id, round(time.monotonic() - started))
