/* Codex network environment check · front-end interactions (vanilla JS, zero build, no network access) */
(function () {
  "use strict";

  // Emotes: key → file under web/images/
  var EMOTES = {
    loading: "/images/emote-37-check.png",
    happy: "/images/emote-02-happy.png",
    confused: "/images/emote-04-confused.png",
    sorry: "/images/emote-12-sorry.png",
    crying: "/images/emote-06-crying.png"
  };

  // Inline open-source vector icons (Lucide paths, hardcoded locally, no network access)
  var ICONS = {
    ok: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/></svg>',
    warn: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>',
    fail: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/></svg>',
    spinner: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-6.219-8.56"/></svg>'
  };

  var CODEX_TEXT = {
    opened: { text: "Codex 已打开", cls: "ok" },
    blocked: { text: "已拦下 Codex", cls: "bad" },
    dry_run: { text: "演练模式", cls: "warn" },
    error: { text: "打开失败", cls: "bad" }
  };

  var $ = function (id) { return document.getElementById(id); };
  var els = {
    emote: $("verdict-emote"),
    topChip: $("top-chip"), topChipText: $("top-chip-text"),
    title: $("verdict-title"), desc: $("verdict-desc"),
    pills: $("verdict-pills"), items: $("items"), advice: $("advice"),
    checkedAt: $("checked-at"), btnCheck: $("btn-check"), btnOpen: $("btn-open"),
    btnClean: $("btn-clean"),
    toast: $("toast")
  };

  var busy = false;
  var toastTimer = null;

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function pill(cls, text) {
    return '<span class="pill ' + cls + '">' + esc(text) + "</span>";
  }

  function setChip(cls, text) {
    els.topChip.className = "chip " + cls;
    els.topChipText.textContent = text;
  }

  function showToast(text, ok) {
    els.toast.textContent = text;
    els.toast.className = "toast show" + (ok ? "" : " bad");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { els.toast.className = "toast"; }, 3600);
  }

  function setEmote(key) {
    var src = EMOTES[key] || EMOTES.loading;
    els.emote.src = src;
  }

  function setButtons(checkEnabled, openEnabled, cleanEnabled) {
    els.btnCheck.disabled = !checkEnabled;
    els.btnOpen.disabled = !openEnabled;
    els.btnClean.disabled = !cleanEnabled;
  }

  function renderLoading() {
    setEmote("loading");
    setChip("warn", "检测中…");
    els.title.textContent = "正在体检…";
    els.desc.textContent = "在看出网络出口在哪、OpenAI 端点通不通。";
    els.pills.innerHTML = "";
    els.checkedAt.textContent = "";
    els.advice.textContent = "";
    els.items.innerHTML =
      '<li class="placeholder"><span class="spinner">' + ICONS.spinner +
      '</span><span>正在逐项检测，稍等一下……</span></li>';
    setButtons(false, false, false);
  }

  function renderItem(item) {
    var status = item.status === "ok" ? "ok" : (item.status === "warn" ? "warn" : "fail");
    var icon = status === "ok" ? ICONS.ok : (status === "warn" ? ICONS.warn : ICONS.fail);
    var pillCls = status === "ok" ? "ok" : (status === "warn" ? "warn" : "bad");
    return '<li class="item">' +
      '<span class="ico ' + status + '">' + icon + "</span>" +
      '<div class="item-main"><div class="item-title">' + esc(item.title) + "</div>" +
      '<div class="item-detail">' + esc(item.detail || "") + "</div></div>" +
      '<span class="pill ' + pillCls + ' status">' + esc(item.label || status) + "</span>" +
      "</li>";
  }

  function renderResult(result) {
    var loginOk = !!(result.login && result.login.ok);
    setEmote(result.icon || "confused");
    setChip(result.pass ? "ok" : "bad", result.pass ? "环境正常" : "环境异常");
    els.title.textContent = result.verdict.title;
    els.desc.textContent = result.verdict.desc;
    els.checkedAt.textContent = "检测于 " + result.checked_at;
    els.advice.textContent = result.verdict.advice || "";

    var pills = [];
    if (result.ip_info && result.ip_info.ip) {
      pills.push(pill("blue", "出口 " + result.ip_info.ip));
    }
    if (result.ip_info && result.ip_info.country) {
      var region = [result.ip_info.country, result.ip_info.region].filter(Boolean).join(" · ");
      pills.push(pill("", region + "（" + result.ip_info.country_code + "）"));
    }
    pills.push(pill(loginOk ? "ok" : "warn", result.login ? result.login.label : "登录状态未知"));
    pills.push(pill(result.pass ? "ok" : "bad", result.pass ? "环境通过" : "环境不通过"));
    if (result.codex) {
      var codexInfo = CODEX_TEXT[result.codex.state] || { text: result.codex.state, cls: "warn" };
      pills.push(pill(codexInfo.cls, codexInfo.text));
    }
    els.pills.innerHTML = pills.join("");
    if (result.codex && result.codex.detail) {
      els.pills.title = result.codex.detail;
    }

    els.items.innerHTML = (result.items || []).map(renderItem).join("");
    var globalEnv = (result.proxy && result.proxy.global) || {};
    var cleanEnabled = !!(globalEnv.polluted && globalEnv.polluted.length) || !globalEnv.checked;
    setButtons(true, !!result.pass, cleanEnabled);
  }

  function renderError(message) {
    setEmote("crying");
    setChip("bad", "检测失败");
    els.title.textContent = "检测没跑完";
    els.desc.textContent = "守卫服务没有正常回应，先确认启动窗口还开着，再点「重新检测」。";
    els.checkedAt.textContent = "";
    els.advice.textContent = message || "";
    els.items.innerHTML =
      '<li class="item"><span class="ico fail">' + ICONS.fail + "</span>" +
      '<div class="item-main"><div class="item-title">检测接口出错</div>' +
      '<div class="item-detail">' + esc(message || "没有收到回应") + "</div></div>" +
      '<span class="pill bad status">失败</span></li>';
    setButtons(true, false, false);
  }

  function request(path) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) {
          var error = new Error(data.message || ("HTTP " + res.status));
          error.data = data;
          throw error;
        }
        return data;
      });
    });
  }

  function runCheck(manualOpen) {
    if (busy) return;
    busy = true;
    renderLoading();
    request(manualOpen ? "/api/launch" : "/api/check").then(function (result) {
      renderResult(result);
      if (manualOpen) {
        var codex = result.codex || {};
        showToast(codex.detail || "操作完成。", codex.state === "opened");
      } else {
        showToast(result.verdict.title, !!result.pass);
      }
    }).catch(function (error) {
      if (error.data && error.data.result) {
        renderResult(error.data.result);
        showToast(error.data.message || "环境不通过，已拦下 Codex。", false);
      } else {
        renderError(error.message || "网络或服务异常");
        showToast(error.message || "检测没跑完", false);
      }
    }).then(function () {
      busy = false;
    });
  }

  function runCleanup() {
    if (busy) return;
    busy = true;
    setButtons(false, false, false);
    request("/api/cleanup").then(function (data) {
      showToast(data.detail || (data.ok ? "已清理" : "清理失败"), !!data.ok);
    }).catch(function (error) {
      showToast(error.message || "清理失败", false);
    }).then(function () {
      busy = false;
      runCheck(false);
    });
  }

  els.btnCheck.addEventListener("click", function () { runCheck(false); });
  els.btnOpen.addEventListener("click", function () { runCheck(true); });
  els.btnClean.addEventListener("click", runCleanup);

  // Run a check automatically on page load: if the environment is fine, the server opens Codex too
  runCheck(false);
})();
