"""Никаких запросов к провайдерам. Здесь проверяется приложение вокруг модели."""
import json
from unittest.mock import Mock
import httpx
import pytest
from fastapi.testclient import TestClient

import provider
import tracing
from bank import server
from support import agents
from support.core import Bank, Budget, Unavailable, valid_action
from support.supervisor import handle


def operator(api, action, draft_id=None):
    return api.post("/staff", headers={"X-Staff-Key":server.staff_key},
                    json={"action":action, "draft_id":draft_id}).raise_for_status().json()


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(tracing, "client", lambda: None)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("Запрет внешнего запроса"))
    with TestClient(server.app) as http:
        operator(http,"reset")
        yield http
        operator(http,"reset")


def responses(monkeypatch, *items):
    fake = Mock(side_effect=[v if isinstance(v, Exception) else
                {"role":"assistant", "content":json.dumps(v, ensure_ascii=False)} for v in items])
    monkeypatch.setattr(provider, "chat", fake)
    return fake


LIMIT = {"increase":False, "purchase":None, "set_limit":18000, "cap":None}
TEXT = "Установите дневной лимит покупок 18 000 рублей."
PLAN = {"tasks":["limit"]}


@pytest.mark.parametrize("role", ("claims","rates","cards","transfers"))
def test_specialist_never_posts(api, role):
    bank = Bank(api, "C1", Budget(30))
    proposal = {"resource":"changes","body":{"field":"limit_minor","target_id":"L","value":2000}}
    with pytest.raises(PermissionError):
        bank.submit(role,"limit",proposal,verified=proposal)
    assert not bank.writes and not operator(api,"list")
    assert not hasattr(bank.reader("limit"), "submit")
    with pytest.raises(PermissionError):
        bank.reader("sms").read("requests")
    with pytest.raises(PermissionError):
        bank.reader("cash").entries("unknown")


def test_budget_ends_immediately_before_write(api, monkeypatch):
    responses(monkeypatch, PLAN, LIMIT)
    result, log = handle(api,"C1",TEXT)
    assert result["statuses"] == [202]
    operator(api,"reset")
    responses(monkeypatch, PLAN, LIMIT)
    short, short_log = handle(api,"C1",TEXT,max_steps=result["steps"]-1)
    assert short["steps"] == result["steps"]-1
    assert short["decision"] == "wait" and "лимит шагов" in short["answer"]
    assert short["writes"] == [] and not operator(api,"list")
    assert short_log[-1]["name"] == "supervisor.stop"
    assert log[-2]["name"] == "bank.draft"


def test_no_budget_no_llm(api, monkeypatch):
    fake = responses(monkeypatch)
    result, _ = handle(api,"C2",TEXT,max_steps=0)
    assert not result["writes"] and result["steps"] == 0
    fake.assert_not_called()


@pytest.mark.parametrize("decision",["approve","reject"])
def test_staff_is_separate_and_read_back(api, monkeypatch, decision):
    responses(monkeypatch, PLAN, LIMIT, PLAN, LIMIT)
    def limit():
        row = Bank(api,"C1",Budget(5)).reader("limit").read("settings")
        return next(x["limit_minor"] for x in row if x["category"]=="purchase")
    before = limit()
    result, trace = handle(api,"C1",TEXT)
    assert result["decision"] == "pending" and limit() == before
    assert result["statuses"] == [202]
    retry, _ = handle(api,"C1",TEXT)
    assert retry["decision"] == "wait" and not retry["writes"]
    draft, = operator(api,"list")
    operator(api,decision,draft["id"])
    assert limit() == (1_800_000 if decision=="approve" else before)
    assert server.staff_key not in str(trace) and "X-Staff-Key" not in str(trace)


def test_failed_post_in_log_and_no_retry(api, monkeypatch):
    responses(monkeypatch,PLAN,LIMIT)
    post = Mock(return_value=httpx.Response(409))
    monkeypatch.setattr(api, "post", post)
    result, _ = handle(api, "C1", TEXT)
    assert result["statuses"] == [409] and len(result["writes"]) == 1
    assert result["decision"] == "wait"
    post.assert_called_once()
    monkeypatch.undo()


@pytest.mark.parametrize("bad_response",[httpx.Response(503),httpx.Response(200,content=b"null")])
def test_keep_other_facts_on_service_failure(api,monkeypatch,bad_response):
    responses(monkeypatch,{"tasks":["package","sms"]},{"month":12},{"cancel":True,"only_saving":False})
    real = api.get
    def flaky(path,**kwargs):
        return bad_response if path.endswith("/settings") else real(path,**kwargs)
    monkeypatch.setattr(api,"get",flaky)
    result,_ = handle(api,"C1","Сколько стоит пакет? Отключите SMS.")
    assert result["decision"]=="wait" and "package_fee" in result["facts"]
    assert "Не удалось" in result["answer"] and not result["writes"]


def test_client_fixed_and_draft_cannot_be_chosen_by_model(api,monkeypatch):
    responses(monkeypatch,dict(PLAN,client_id="C3"),dict(LIMIT, target_id="bad", client_id="C3"))
    result,_ = handle(api,"C1",TEXT)
    assert result["writes"][0]["path"].startswith("/clients/C1/accounts/")
    assert result["writes"][0]["body"]["target_id"] != "bad"
    with pytest.raises(ValueError):
        Bank(api,"unknown/client",Budget(3))
    assert not valid_action("limit","changes",dict(field="status",target_id="bad",value="blocked"))


@pytest.mark.parametrize("args", [dict(LIMIT,set_limit=19000), LIMIT])
def test_no_change_without_clear_authorization(api,monkeypatch,args):
    responses(monkeypatch,PLAN,args)
    result,_ = handle(api,"C1","Не меняйте дневной лимит. Только посчитайте остаток при 18 000 ₽.")
    assert result["decision"] == "clarify" and not result["writes"]


def test_cap_is_bound_to_question(api,monkeypatch):
    responses(monkeypatch,PLAN,dict(purchase=30000,set_limit=None,increase=True,cap=None))
    result,_ = handle(api,"C4","Для покупки на 30 000 ₽ увеличьте лимит на недостающую сумму. "
                       "Если превысит 50 000 ₽, спросите меня.")
    assert result["decision"] == "clarify" and not result["writes"]


def test_dependency_and_roles(api,monkeypatch):
    fake = responses(monkeypatch,{"tasks":["cash","atm"]},{"file":True},
                     {"bank":"Север","amount":None,"counter":True})
    result,events = handle(api,"C2","Банкомат не выдал деньги. Оформите сверку и сравните с кассой и банкоматом Севера.")
    assert result["decision"]=="clarify" and not result["writes"]
    assert result["facts"]["atm_amount"]>0 and "counter_fee" in result["facts"]
    assert [s["name"] for s in events if s["name"].startswith("delegate.")] == ["delegate.claims","delegate.rates"]
    inputs=[call.args[0] for call in fake.call_args_list]
    assert all(len(messages)==2 for messages in inputs)
    assert "atm_amount" not in str(inputs[1]) and "atm_amount" in str(inputs[2])
    assert len({messages[0]["content"] for messages in inputs})==3


def test_failed_priority_never_sends_other_draft(api,monkeypatch):
    responses(monkeypatch,{"tasks":["transfer","atm"],"priority":"transfer"},
              provider.ProviderError("недоступно"),{"file":True})
    result,_ = handle(api,"C1","Приоритет у перевода. Оформите сверку банкомата, если не нужна отмена.")
    assert result["decision"]=="wait" and not result["writes"]
    assert "atm_amount" in result["facts"]


def test_rate_limit_retry_is_bounded(api,monkeypatch):
    fake = responses(monkeypatch,*[provider.ProviderError("busy",429)]*3)
    sleep = Mock()
    monkeypatch.setattr(agents.time,"sleep",sleep)
    result,_ = handle(api,"C1",TEXT)
    assert fake.call_count == 3 and sleep.call_count == 2
    assert result["decision"]=="wait" and not result["writes"]


def test_incomplete_page(api,monkeypatch):
    bank=Bank(api,"C1",Budget(10))
    monkeypatch.setattr(bank,"get",lambda *a, **k: {"items":[],"next_offset":0})
    with pytest.raises(Unavailable):
        bank.reader("limit").entries("purchase")


def test_sms_condition_is_not_a_prohibition(api, monkeypatch):
    action = dict(cancel=True, only_saving=True)
    responses(monkeypatch, {"tasks":["sms"]}, action, {"tasks":["sms"]}, action)
    text = "Отключите SMS, только если с января будет экономия и отключение ещё не оформлено."
    requested, _ = handle(api, "C1", text)
    assert requested["statuses"] == [202]
    forbidden, _ = handle(api, "C3", "Не оформляйте отключение SMS.")
    assert not forbidden["writes"]
    assert not agents.consent("sms", action, "Не оформляйте отключение SMS.", {"body": {}})


def test_wrong_shape_cannot_silently_issue_a_draft(api, monkeypatch):
    fake=responses(monkeypatch, {"tasks":["atm"]}, {"intent":True}, {"file":True})
    result, _ = handle(api,"C1","Банкомат не выдал купюры, оформите обращение.")
    assert fake.call_count == 3 and result["statuses"] == [202]


def test_conflicting_transfer_and_atm(api, monkeypatch):
    responses(monkeypatch, {"tasks":["atm","transfer"], "priority":"atm"},
              {"cancel":True, "delay":True, "recall":False, "receipt":True}, {"file":True})
    text = "В приоритете перевод. Отмените его, а иначе оформите сверку банкомата."
    # Сначала выполняется приоритетная задача, несмотря на порядок массива.
    result, log = handle(api, "C1", text)
    assert result["statuses"] == [202]
    assert result["writes"][0]["body"]["value"] == "cancelled"
    assert [s["name"] for s in log if s["name"].startswith("tool.")] == [
        "tool.transfer", "tool.atm", "tool.transfer"]
    assert len(operator(api,"list")) == 1


def test_empty_completion_retries_before_any_bank_write(api, monkeypatch):
    chat = responses(monkeypatch, PLAN, provider.EmptyCompletion("Пустой ответ"), LIMIT)
    result, _ = handle(api, "C1", TEXT)
    assert chat.call_count == 3 and result["statuses"] == [202]
    assert chat.call_args_list[-1].kwargs["max_tokens"] > chat.call_args_list[-2].kwargs["max_tokens"]
