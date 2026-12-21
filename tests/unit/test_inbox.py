"""Inbox（S6-3 / kanban #189）の単体テスト。

固定するのは計画書 第6章「相互相談と招集」と 16.3・16.5・16.7 の規則——宛先上限3・
同格からの task 禁止・祖先への送信拒否と追問の例外・深さ3の拒否・追問の depth 継承・
畳み込み窓50・consults_sent は宛先行数・冪等鍵は宛先ごと・TTL 超の consult は expired で確定。

時刻はすべて注入する（now=）。実時計に依存させると日付跨ぎの検証ができない。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from nous.services.inbox import KINDS, InboxRejected, InboxService
from nous.services.orchestrator import OrchestratorLedger

JST = ZoneInfo("Asia/Tokyo")
T0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=JST)


@pytest.fixture
def ledger(tmp_path) -> OrchestratorLedger:
    return OrchestratorLedger(tmp_path / "orchestrator.sqlite")


@pytest.fixture
def inbox(ledger) -> InboxService:
    return InboxService(ledger)


#: send() の宛先実在判定に通す persona。弾かれる側（ghost 等）はここに入れない。
_PERSONAS = ("a", "b", "c", "d", "e", "herta", "ruan", "x", "y", "z", "doll011")


@pytest.fixture(autouse=True)
def _personas(personas):
    personas(*_PERSONAS)


def _status(inbox: InboxService, correlation_id: str) -> list[str]:
    return [row["status"] for row in inbox.thread(correlation_id)]


def test_rejects_self_send(inbox):
    with pytest.raises(InboxRejected):
        inbox.send("herta", ["herta", "ruan"], "consult", {"text": "同じ相手"}, now=T0)


def test_rejects_four_recipients_and_allows_three(inbox):
    with pytest.raises(InboxRejected):
        inbox.send("herta", ["a", "b", "c", "d"], "consult", {"text": "招集"}, now=T0)

    ids = inbox.send("herta", ["a", "b", "c"], "consult", {"text": "招集"}, now=T0)

    assert len(ids) == 3


def test_task_requires_authority(inbox):
    """同格の task は拒否。人間・親・Orchestrator（sender_is_authority）だけが発行できる。"""
    with pytest.raises(InboxRejected):
        inbox.send("herta", ["ruan"], "task", {"text": "実装して"}, now=T0)

    ids = inbox.send("herta", ["ruan"], "task", {"text": "実装して"}, sender_is_authority=True, now=T0)

    assert len(ids) == 1


def test_rejects_unknown_recipient(inbox):
    """宛先は実在の persona だけ。一過性のセッションIDを積むと配達で必ず失敗する。"""
    with pytest.raises(InboxRejected) as exc:
        inbox.send("herta", ["ghost"], "consult", {"text": "誰？"}, now=T0)

    assert "ghost" in str(exc.value), "どの宛先が実在しないか分からない"


def test_rejects_unknown_recipient_for_task(inbox):
    """task も同じ。権限があっても宛先の実在は要る。"""
    with pytest.raises(InboxRejected) as exc:
        inbox.send("herta", ["ghost"], "task", {"text": "実装して"}, sender_is_authority=True, now=T0)

    assert "ghost" in str(exc.value)


def test_accepts_existing_recipient(inbox):
    """実在する宛先は今までどおり通る（入口検証を足しても送信経路を殺さない）。"""
    ids = inbox.send("herta", ["ruan"], "consult", {"text": "助言くれ"}, now=T0)

    assert len(ids) == 1


def test_reply_to_non_persona_sender_is_allowed(inbox):
    """reply の宛先は元の送信者（人間・セッション）。persona でなくても通す。"""
    ids = inbox.send("ruan", ["human"], "reply", {"text": "答え"}, now=T0)

    assert len(ids) == 1


def test_rejects_path_separator_recipient(inbox, tmp_path):
    """区切り・親参照は実在判定の前に弾く（persona_dir の外を指す入口にしない）。

    / は Path の結合で persona_dir を捨てるので、判定に渡すと必ず「実在」になる。
    """
    (tmp_path / "outside_persona").mkdir()

    for recipient in ("../outside_persona", "a/b", "..", "/", "\\"):
        with pytest.raises(InboxRejected):
            inbox.send("herta", [recipient], "consult", {"text": "x"}, now=T0)


def test_rejects_depth_three_consult(inbox):
    """depth=3 になる **consult** の書込は拒否（16.7）。拒否は consult に限定する。

    reply/report にまで掛けると、相談に追い質が1回入っただけで会話スレッドが
    4発目で死ぬ（REVIEW 指摘 #5）。
    """
    m0 = inbox.send("a", ["b"], "consult", {"n": 0}, correlation_id="d1", now=T0)[0]
    # 新規宛先への consult は必ず世代が進む（c は親の対でも招集済みでもない）。
    m1 = inbox.send("b", ["c"], "consult", {"n": 1}, correlation_id="d1", in_reply_to=m0, now=T0)[0]
    m2 = inbox.send("c", ["d"], "consult", {"n": 2}, correlation_id="d1", in_reply_to=m1, now=T0)[0]

    with pytest.raises(InboxRejected):
        inbox.send("d", ["e"], "consult", {"n": 3}, correlation_id="d1", in_reply_to=m2, now=T0)

    assert [row["depth"] for row in inbox.thread("d1")] == [0, 1, 2]


def test_follow_up_inherits_depth(inbox):
    """追問（未終了 consult への追加発話）は depth を増やさない（第6章）。"""
    m0 = inbox.send("a", ["b"], "consult", {"q": 0}, correlation_id="d2", now=T0)[0]
    m1 = inbox.send("b", ["a"], "consult", {"q": 1}, correlation_id="d2", in_reply_to=m0, now=T0)[0]
    m2 = inbox.send("a", ["b"], "consult", {"q": 2}, correlation_id="d2", in_reply_to=m1, now=T0)[0]

    depths = {row["message_id"]: row["depth"] for row in inbox.thread("d2")}

    assert depths[m0] == 0
    assert depths[m1] == depths[m0]
    assert depths[m2] == depths[m1]

    # 終わった consult（acked）への発話は追問ではないので次の世代になる。
    inbox.ack(m1)
    m3 = inbox.send("a", ["b"], "consult", {"q": 3}, correlation_id="d2", in_reply_to=m1, now=T0)[0]

    depths = {row["message_id"]: row["depth"] for row in inbox.thread("d2")}
    assert depths[m3] == depths[m1] + 1


def test_rejects_ancestor_but_allows_follow_up_to_recruited_member(inbox):
    """祖先（依頼元の連鎖）への送信は拒否。ただし根から招集済みの参加者への追問は許可。

    根は b -> [a]。連鎖は b/a が交互に追問を返す形で、a は「根から招集された参加者」。
    """
    m0 = inbox.send("b", ["a"], "consult", {"q": 0}, correlation_id="d3", now=T0)[0]
    m1 = inbox.send("a", ["b"], "consult", {"q": 1}, correlation_id="d3", in_reply_to=m0, now=T0)[0]
    m2 = inbox.send("b", ["a"], "consult", {"q": 2}, correlation_id="d3", in_reply_to=m1, now=T0)[0]

    # b は祖先だが根の招集相手ではない（根の宛先は a だけ）ので拒否。
    with pytest.raises(InboxRejected):
        inbox.send("c", ["b"], "consult", {"q": 3}, correlation_id="d3", in_reply_to=m2, now=T0)

    # a は祖先だが根から招集済みなので、同一 correlation の追問は通る。
    ids = inbox.send("c", ["a"], "consult", {"q": 4}, correlation_id="d3", in_reply_to=m2, now=T0)

    assert len(ids) == 1


def test_coalesces_duplicate_body_within_window(inbox):
    """同一 (sender, recipient, body_digest) は直近50メッセージの窓で1行に畳む。"""
    body = {"text": "同じ相談"}
    first = inbox.send("a", ["b"], "consult", body, correlation_id="d4", now=T0)[0]
    again = inbox.send("a", ["b"], "consult", body, correlation_id="d4", now=T0)[0]

    assert again == first
    assert len([row for row in inbox.thread("d4") if row["recipient_id"] == "b"]) == 1

    # 窓（直近50行）を埋めると、同じ本文でも畳まれず新しい行になる。
    # chat は起床予算を食うので、窓を埋めるのは予算の対象外の report で行う。
    for index in range(50):
        inbox.send("a", ["b"], "report", {"n": index}, now=T0)

    newest = inbox.send("a", ["b"], "consult", body, correlation_id="d4", now=T0)[0]

    assert newest != first


def test_consult_counts_per_recipient_row(inbox, ledger):
    """招集1回で宛先3件なら consults_sent は 3 増える（1ではない）。"""
    inbox.send("a", ["b", "c", "d"], "consult", {"q": 1}, now=T0)

    assert ledger.usage("a", "2026-12-01")["consults_sent"] == 3


def test_rejects_consult_over_daily_limit(inbox, ledger):
    for index in range(6):
        inbox.send("a", ["x", "y", "z"], "consult", {"q": index}, now=T0)

    # 18 件使用済み。2 宛先で 20 件（上限ちょうど）は通り、次の 1 件で超える。
    inbox.send("a", ["x", "y"], "consult", {"q": "limit"}, now=T0)
    assert ledger.usage("a", "2026-12-01")["consults_sent"] == 20

    with pytest.raises(InboxRejected):
        inbox.send("a", ["x"], "consult", {"q": "over"}, now=T0)


def test_idempotency_key_is_issued_per_recipient_row(inbox):
    """seed 1本で2宛先に書いても衝突しない。再送は同じ2行に畳まれる。"""
    ids = inbox.send("a", ["b", "c"], "consult", {"q": 1}, correlation_id="d5", idempotency_key="seed", now=T0)

    keys = {row["idempotency_key"] for row in inbox.thread("d5")}
    assert len(set(ids)) == 2
    assert keys == {"seed:b", "seed:c"}

    again = inbox.send("a", ["b", "c"], "consult", {"q": 1}, correlation_id="d5", idempotency_key="seed", now=T0)

    assert again == ids
    assert len(inbox.thread("d5")) == 2


def test_expire_marks_ttl_consult_and_never_restores_pending(inbox):
    message_id = inbox.send("a", ["b"], "consult", {"q": 1}, correlation_id="d6", ttl_seconds=10, now=T0)[0]

    assert inbox.expire(now=T0 + timedelta(seconds=9)) == []
    assert inbox.expire(now=T0 + timedelta(seconds=11)) == [message_id]
    assert _status(inbox, "d6") == ["expired"]
    assert inbox.expire(now=T0 + timedelta(days=2)) == []


def test_acked_rows_do_not_return_to_poll(inbox):
    message_id = inbox.send("a", ["b"], "consult", {"q": 1}, now=T0)[0]

    assert [row["message_id"] for row in inbox.poll("b", now=T0)] == [message_id]
    # poll しただけの行は同じターン内で取り返さない（ack は呼び出し側の責務）。
    assert inbox.poll("b", now=T0) == []

    assert inbox.ack(message_id) is True
    assert inbox.poll("b", now=T0) == []
    assert inbox.ack(message_id) is False


def test_fail_returns_to_pending_until_third_attempt(inbox):
    message_id = inbox.send("a", ["b"], "report", {"r": 1}, correlation_id="d7", now=T0)[0]

    assert inbox.fail(message_id, now=T0) is True
    assert _status(inbox, "d7") == ["pending"]
    assert inbox.fail(message_id, now=T0) is True
    assert _status(inbox, "d7") == ["pending"]

    assert inbox.fail(message_id, now=T0) is True
    assert _status(inbox, "d7") == ["failed"]
    assert inbox.fail(message_id, now=T0) is False


def test_local_date_is_jst_calendar_day(inbox, ledger):
    """aware な JST 15:30 はその日。+9h して翌日にする罠を踏まない。"""
    inbox.send("a", ["b"], "consult", {"q": 1}, now=datetime(2026, 12, 1, 15, 30, tzinfo=JST))

    assert ledger.usage("a", "2026-12-01")["consults_sent"] == 1
    assert ledger.usage("a", "2026-12-02")["consults_sent"] == 0


def test_poll_lease_returns_row_after_expiry(inbox):
    """ack しなかった行は、poll の lease が切れたら再配送される（行を永久に握らない）。"""
    message_id = inbox.send("a", ["b"], "report", {"r": 1}, correlation_id="d8", now=T0)[0]

    assert [row["message_id"] for row in inbox.poll("b", now=T0)] == [message_id]
    assert inbox.poll("b", now=T0 + timedelta(seconds=60)) == []
    assert [row["message_id"] for row in inbox.poll("b", now=T0 + timedelta(hours=1))] == [message_id]


def test_fail_defers_poll_until_available_at(inbox):
    message_id = inbox.send("a", ["b"], "report", {"r": 1}, correlation_id="d9", now=T0)[0]

    inbox.fail(message_id, now=T0)

    assert inbox.poll("b", now=T0) == []
    assert [row["message_id"] for row in inbox.poll("b", now=T0 + timedelta(minutes=5))] == [message_id]


# ---- REVIEW で見つけた実バグの回帰網 ----


def test_reply_advances_depth_and_stops_at_limit(inbox):
    """返答は深さを進める（consult への返信だからと据え置きにすると上限が効かない）。

    実測: 据え置き実装では 0→0→1 としか進まず、3世代目が通ってしまった。
    深さは進むが、**拒否は consult だけ**なので reply は深さ4以降も通る。
    """
    svc = inbox
    m0 = svc.send("herta", ["doll011"], "consult", {"q": "0"})[0]
    # 返信は親の送信元にだけ返せる（型で縛る）。深さは返信でも進む。
    m1 = svc.send("doll011", ["herta"], "reply", {"q": "1"}, in_reply_to=m0)[0]
    m2 = svc.send("herta", ["doll011"], "reply", {"q": "2"}, in_reply_to=m1)[0]

    depths = [(r["sender_id"], r["depth"]) for t in svc.recent_threads() for r in t]
    assert depths == [("herta", 0), ("doll011", 1), ("herta", 2)], depths

    # reply は深さで止めない（止まるのは consult）。会話スレッドを4発目で殺さない。
    m3 = svc.send("doll011", ["herta"], "reply", {"q": "3"}, in_reply_to=m2)
    assert len(m3) == 1


def test_followup_consult_keeps_depth(inbox):
    """追問（未終了 consult を consult で追う）は深さを増やさない（第6章・16.3）。"""
    svc = inbox
    c0 = svc.send("herta", ["doll011"], "consult", {"q": "追0"})[0]
    svc.send("herta", ["doll011"], "consult", {"q": "追1"}, in_reply_to=c0)

    depths = [(r["kind"], r["depth"]) for t in svc.recent_threads() for r in t]
    assert depths == [("consult", 0), ("consult", 0)], depths


def test_reply_inherits_correlation(inbox):
    """返信は親の相関を継ぐ。継がないと1つの相談が返答ごとに別スレッドへ割れる。"""
    svc = inbox
    m0 = svc.send("herta", ["doll011"], "consult", {"q": "0"})[0]
    m1 = svc.send("doll011", ["herta"], "reply", {"q": "1"}, in_reply_to=m0)[0]
    svc.send("herta", ["ruan"], "report", {"q": "2"}, in_reply_to=m1)

    assert len(svc.recent_threads()) == 1, "相関が割れている"


def test_expired_consult_does_not_block_the_requester(inbox):
    """期限切れは requester を止めない（依頼元のキューに残らず、pending にも戻らない）。"""
    from datetime import timedelta

    sent = inbox.send("herta", ["doll011"], "consult", {"q": "助言くれ"}, now=T0)[0]
    cid = next(t for t in inbox.recent_threads() if any(m["message_id"] == sent for m in t))[0]["correlation_id"]

    # 23時間後はまだ有効（TTL は24時間）
    assert inbox.expire(now=T0 + timedelta(hours=23)) == []
    assert _status(inbox, cid) == ["pending"]

    # 25時間後は expired で確定し、pending に戻さない
    assert inbox.expire(now=T0 + timedelta(hours=25)) == [sent]
    assert _status(inbox, cid) == ["expired"]
    assert inbox.thread(cid)[0]["status"] != "pending"

    # 依頼元（herta）のキューには何も残らない＝ターンは止まらない
    assert inbox.peek("herta") == []


def test_drain_is_idempotent_across_cycles(ledger, inbox):
    """毎巡回で同じ consult からジョブが積み増されない（job_id が量子化されている）。"""
    from datetime import datetime

    inbox.send("herta", ["doll011"], "consult", {"q": "助言"}, now=datetime(2026, 12, 1, 12, tzinfo=JST))

    # main.py の _drain_inbox と同じ手順を3巡回ぶん回す
    for _ in range(3):
        for row in inbox.pending_wakeups():
            ledger.add_job(f"inbox:{row['recipient_id']}:{row['message_id']}", "activity", row["recipient_id"])

    assert len(ledger.jobs()) == 1, "巡回ごとにジョブが増えている"


def test_consults_daily_cap_cannot_be_bypassed_with_new_correlation(inbox):
    """新しい correlation_id を振っても consults_sent の日次上限は回避できない。"""
    from datetime import datetime

    now = datetime(2026, 12, 1, 12, tzinfo=JST)

    with pytest.raises(InboxRejected):
        for i in range(10):
            inbox.send("herta", ["a", "b", "c"], "consult", {"q": f"t{i}"}, now=now)


# ---- REVIEW 指摘 #3/#4/#5/#6/#7 の回帰網 ----


def test_expired_consult_can_be_reconsulted_with_same_body(inbox):
    """期限切れの相談は同一本文で再送できる（新しい consult 行が作られる）。

    畳み込みを pending に絞らないと、16.5 が再招集の正規経路とした操作が
    「成功」の返事とともに黙って消える（REVIEW 指摘 #3）。
    """
    from datetime import timedelta

    first = inbox.send("herta", ["doll011"], "consult", {"q": "同じ本文"}, now=T0)[0]
    inbox.expire(now=T0 + timedelta(days=2))

    second = inbox.send("herta", ["doll011"], "consult", {"q": "同じ本文"}, now=T0 + timedelta(days=3))[0]

    assert second != first, "期限切れに畳まれて再招集が消えた"
    assert len({m["message_id"] for t in inbox.recent_threads() for m in t}) == 2


def test_consult_relay_to_new_recipient_advances_depth(inbox):
    """未終了 consult でも**新規宛先**への相談は世代が進む（REVIEW 指摘 #4）。

    「親が未終了の consult なら据え置き」だけだと A→B→C→D の相談リレーが
    永久に depth 0 で伸びる。
    """
    m0 = inbox.send("a", ["b"], "consult", {"n": 0}, correlation_id="r1", now=T0)[0]
    # b が c へ（c は親の対でも招集済みでもない）= 新しい世代
    m1 = inbox.send("b", ["c"], "consult", {"n": 1}, correlation_id="r1", in_reply_to=m0, now=T0)[0]
    m2 = inbox.send("c", ["d"], "consult", {"n": 2}, correlation_id="r1", in_reply_to=m1, now=T0)[0]

    depths = {row["message_id"]: row["depth"] for row in inbox.thread("r1")}
    assert depths[m1] == depths[m0] + 1
    assert depths[m2] == depths[m1] + 1


def test_reply_is_not_rejected_by_depth_limit(inbox):
    """深さの拒否は consult 限定。reply は深くても通る（会話を4発目で殺さない）。"""
    m0 = inbox.send("a", ["b"], "consult", {"n": 0}, now=T0)[0]
    prev = m0
    # 返信は親の送信元にだけ返す。往復でも深さは進む（殺すのは consult の連鎖だけ）。
    for index, (sender, recipient) in enumerate([("b", "a"), ("a", "b"), ("b", "a"), ("a", "b"), ("b", "a")]):
        prev = inbox.send(sender, [recipient], "reply", {"n": index}, in_reply_to=prev, now=T0)[0]

    depths = [row["depth"] for row in inbox.recent_threads()[0]]
    assert max(depths) >= 4, f"reply が深さで止められている: {depths}"


def test_reply_to_a_chase_is_allowed(inbox):
    """追問に返せる（REVIEW 2巡目 BLOCKER #1）。

    ルート相談 A→B → A が追問 → B の返信は祖先判定に当たっていたので、2ラウンド目以降
    B は A に何も返せず、返信は生成されるも毎回捨てられていた。
    """
    m0 = inbox.send("a", ["b"], "consult", {"q": 0}, now=T0)[0]
    chase = inbox.send("a", ["b"], "consult", {"q": 1}, in_reply_to=m0, now=T0)[0]
    # これが通らなくなっていた（祖先に a が居るとして拒否）。
    reply = inbox.send("b", ["a"], "reply", {"q": "answer"}, in_reply_to=chase, now=T0)
    assert len(reply) == 1
    assert reply[0] != ""


def test_reply_cannot_be_redirected_to_a_stranger(inbox):
    """reply を装って第三者へ送れない（祖先判定を consult に限ったぶんの型の縛り）。"""
    m0 = inbox.send("a", ["b"], "consult", {"q": 0}, now=T0)[0]
    with pytest.raises(InboxRejected):
        inbox.send("b", ["c"], "reply", {"q": 1}, in_reply_to=m0, now=T0)


def test_correlation_argument_cannot_split_from_parent(inbox):
    """親が解決できるとき、相関の引数が親と違えば拒否する（REVIEW 指摘 #6）。"""
    m0 = inbox.send("a", ["b"], "consult", {"q": 0}, correlation_id="c-parent", now=T0)[0]

    with pytest.raises(InboxRejected):
        inbox.send("b", ["a"], "reply", {"q": 1}, correlation_id="c-other", in_reply_to=m0, now=T0)


def test_unreplied_is_scoped_to_sender(inbox):
    """期限切迫レーダーは自分の送った相談だけ（REVIEW 2巡目 #5）。

    他人が誰に何を相談したかは受信境界の外。
    """
    from datetime import timedelta

    inbox.send("a", ["b"], "consult", {"secret": "a の相談"}, now=T0, ttl_seconds=60)
    inbox.send("c", ["d"], "consult", {"secret": "c の相談"}, now=T0, ttl_seconds=60)
    later = T0 + timedelta(seconds=30)

    assert {r["sender_id"] for r in inbox.unreplied(now=later)} == {"a", "c"}
    assert [r["sender_id"] for r in inbox.unreplied(now=later, sender_id="a")] == ["a"]
    assert inbox.unreplied(now=later, sender_id="d") == []


def test_thread_is_scoped_to_viewer(inbox):
    """viewer を渡すと自分が送った行・宛てられた行だけ（16.3、REVIEW 指摘 #7）。"""
    ids = inbox.send("herta", ["b", "c"], "consult", {"q": "招集"}, now=T0)
    cid = next(t for t in inbox.recent_threads() if any(m["message_id"] == ids[0] for m in t))[0]["correlation_id"]
    inbox.send("c", ["herta"], "reply", {"secret": "c の返答"}, in_reply_to=ids[1], now=T0)

    seen_by_b = inbox.thread(cid, viewer="b")
    # b は自分宛の行だけ。herta→c の行と c→herta の返答は見えない。
    assert {m["message_id"] for m in seen_by_b} == {ids[0]}

    seen_by_admin = inbox.thread(cid)
    assert len(seen_by_admin) == 3


def test_ack_requires_recipient(inbox):
    """recipient を渡すと受信者本人しか ack できない（他人宛の配送を消せない）。"""
    mid = inbox.send("a", ["b"], "consult", {"q": 1}, now=T0)[0]

    assert inbox.ack(mid, recipient="c") is False, "他人宛の行を ack できてしまう"
    assert inbox.ack(mid, recipient="b") is True


# ---- 起床を種別で絞らない（chat の解禁） ----


def test_pending_wakeups_returns_consult_and_chat_and_still_polls(inbox):
    """起床材料は consult と chat の両方。report/reply は起きる理由にならない。"""
    consult = inbox.send("a", ["b"], "consult", {"q": "助言くれ"}, now=T0)[0]
    chat = inbox.send("a", ["b"], "chat", {"text": "元気か"}, now=T0 + timedelta(seconds=1))[0]
    report = inbox.send("a", ["b"], "report", {"r": 1}, now=T0 + timedelta(seconds=2))[0]
    inbox.send("b", ["a"], "reply", {"text": "はい"}, in_reply_to=consult, now=T0 + timedelta(seconds=3))

    rows = inbox.pending_wakeups()

    assert {row["message_id"] for row in rows} == {consult, chat}
    # lease を取らないので、起きたセッション側の poll がそのまま読める。
    polled = inbox.poll("b", now=T0 + timedelta(seconds=4))
    assert {row["message_id"] for row in polled} == {consult, chat, report}


def test_chat_counts_against_the_wakeup_budget(inbox, ledger):
    """chat も同じ consults_sent を食う（予算は相談の数ではなく起こす回数）。"""
    inbox.send("a", ["b"], "chat", {"text": "元気か"}, now=T0)
    assert ledger.usage("a", "2026-12-01")["consults_sent"] == 1

    for index in range(19):
        inbox.send("a", ["z"], "chat", {"text": f"雑談{index}"}, now=T0)
    assert ledger.usage("a", "2026-12-01")["consults_sent"] == 20

    with pytest.raises(InboxRejected):
        inbox.send("a", ["z"], "consult", {"q": "21件目"}, now=T0)


def test_possess_kind_was_removed() -> None:
    """凭依は廃止（#364）。inbox の種別語彙に possess を残さない。"""
    assert "possess" not in KINDS
