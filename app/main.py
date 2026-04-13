from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import FileResponse, JSONResponse
import os
import json
import asyncio

from app.db import Base, engine, SessionLocal
from app.models import Question

app = FastAPI()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
Base.metadata.create_all(bind=engine)

ROOM_CODE = "1234"
QUESTION_DURATION = 15

clients = []
players = {}
answered_players = set()
answer_counts = {"A": 0, "B": 0, "C": 0, "D": 0}

current_question_index = 0
quiz_started = False
question_open = False
auto_task = None


def db_get_questions():
    db = SessionLocal()
    try:
        rows = db.query(Question).order_by(Question.id.asc()).all()
        return rows
    finally:
        db.close()


def get_current_question():
    rows = db_get_questions()
    if not rows:
        return {
            "question_index": 0,
            "question": "Henüz soru yok",
            "options": ["-", "-", "-", "-"]
        }

    q = rows[current_question_index]
    return {
        "question_index": current_question_index + 1,
        "question": q.question,
        "options": [q.option_a, q.option_b, q.option_c, q.option_d]
    }


def get_correct_letter():
    rows = db_get_questions()
    q = rows[current_question_index]
    return ["A", "B", "C", "D"][q.correct]


def get_question_count():
    return len(db_get_questions())


async def broadcast(payload: dict):
    dead = []
    for ws in clients:
        try:
            await ws.send_text(json.dumps(payload))
        except Exception:
            dead.append(ws)

    for ws in dead:
        if ws in clients:
            clients.remove(ws)


async def broadcast_leaderboard():
    await broadcast({"type": "leaderboard", "players": players})


async def broadcast_question():
    await broadcast({
        "type": "question",
        "data": get_current_question(),
        "duration": QUESTION_DURATION
    })


async def broadcast_answer_stats():
    await broadcast({
        "type": "answer_stats",
        "counts": answer_counts,
        "correct_answer": get_correct_letter()
    })


async def close_question():
    global question_open
    question_open = False
    await broadcast({"type": "question_closed", "correct_answer": get_correct_letter()})
    await broadcast_answer_stats()


async def auto_close_question():
    await asyncio.sleep(QUESTION_DURATION)
    if question_open:
        await close_question()


def reset_answer_state():
    global answered_players, answer_counts
    answered_players = set()
    answer_counts = {"A": 0, "B": 0, "C": 0, "D": 0}


@app.get("/")
def root():
    return JSONResponse({"message": "QuizBlast DB admin package hazır"})


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/admin")
def admin():
    return FileResponse(os.path.join(BASE_DIR, "static/admin.html"))


@app.get("/api/questions")
def api_list_questions():
    rows = db_get_questions()
    return {
        "items": [
            {
                "id": q.id,
                "question": q.question,
                "options": [q.option_a, q.option_b, q.option_c, q.option_d],
                "correct": q.correct
            }
            for q in rows
        ]
    }


@app.post("/api/questions")
async def api_add_question(request: Request):
    body = await request.json()

    question = str(body.get("question", "")).strip()
    options = body.get("options", [])
    correct = body.get("correct", None)

    if not question:
        return JSONResponse({"ok": False, "message": "Soru boş olamaz"}, status_code=400)

    if not isinstance(options, list) or len(options) != 4:
        return JSONResponse({"ok": False, "message": "4 seçenek gerekli"}, status_code=400)

    options = [str(x).strip() for x in options]
    if any(not x for x in options):
        return JSONResponse({"ok": False, "message": "Tüm seçenekler dolu olmalı"}, status_code=400)

    if correct not in [0, 1, 2, 3]:
        return JSONResponse({"ok": False, "message": "Doğru cevap 0-3 arası olmalı"}, status_code=400)

    db = SessionLocal()
    try:
        row = Question(
            question=question,
            option_a=options[0],
            option_b=options[1],
            option_c=options[2],
            option_d=options[3],
            correct=correct
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return {"ok": True, "id": row.id}
    finally:
        db.close()


@app.delete("/api/questions/{question_id}")
def api_delete_question(question_id: int):
    db = SessionLocal()
    try:
        row = db.query(Question).filter(Question.id == question_id).first()
        if not row:
            return JSONResponse({"ok": False, "message": "Soru bulunamadı"}, status_code=404)

        db.delete(row)
        db.commit()
        return {"ok": True}
    finally:
        db.close()
