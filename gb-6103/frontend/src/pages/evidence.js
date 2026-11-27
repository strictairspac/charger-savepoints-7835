import { api } from "../api/workbench.js";
import { errorText, field } from "../components/common/fields.js";
import { empty, pageHeading, section } from "../components/common/panel.js";
import { resultTable, table } from "../components/common/table.js";
import { submit } from "../hooks/submit.js";
import { el } from "../utils/dom.js";
import { cell, download, time } from "../utils/format.js";

function reviewForm(id, saved) {
  const form = el("form", {id: "review-form"},
    field("复核意见", el("textarea", {name: "note", required: true, minlength: 3, maxlength: 500, rows: 3})),
    errorText(), el("button", {type: "submit"}, "签署复核"));
  submit(form, async values => saved(await api.submitReview(id, {note: values.get("note")})));
  return form;
}

function signature(review) {
  return el("div", {"data-testid": "reviewed", class: "signature"},
    el("strong", {}, `已签署 · ${review.actor}`), el("p", {}, review.note), el("time", {}, time(review.created_at)));
}

function archivePanel(config, user) {
  if (user.role !== "operator") return null;
  const issue = errorText();
  const outcome = el("div", {"data-testid": "archive-outcome"});
  const form = el("form", {class: "queue-form"},
    field("归档截止日",
      el("input", {name: "cutoff", type: "date", required: true,
        value: new Date(Date.now() - 86_400_000).toISOString().slice(0, 10)}),
      "截止日前已办结并签核的批次移出值班库。"),
    el("label", {class: "field"}, el("span", {}, "确认"),
      el("input", {name: "confirm", type: "checkbox", required: true})),
    el("button", {type: "submit"}, "归档移出"), issue);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const values = new FormData(form);
    issue.textContent = "";
    const cutoff = Math.floor(new Date(`${values.get("cutoff")}T23:59:59`).getTime() / 1000);
    try {
      const batch = await api.sweep({cutoff});
      outcome.replaceChildren(
        el("p", {}, `批次 #${batch.id}：归档 ${batch.archived_count} 个、保留 ${batch.retained_count} 个。`),
        batch.items.length ? table(["原验收编号", "处理", "说明"],
          batch.items.map(item => [`#${item.run_id}`, item.outcome === "archived" ? "已归档" : "保留原批次", item.reason]),
          "归档结果") : empty("没有符合条件的批次。"));
    } catch (error) {
      issue.textContent = error.message;
    }
  });
  return section("往年批次归档", form, outcome);
}

export async function evidencePage(config, user, route) {
  const runs = (await api.runs()).filter(item => item.status === "done");
  const run = route.id ? await api.run(route.id) : runs[0];
  if (!run?.result) return el("div", {class: "page"},
    pageHeading(config.modules[3], null), empty("成功执行一个批次后可以查看、签核和下载证据。"),
    el("a", {href: "#runs"}, config.modules[2]), archivePanel(config, user));

  const review = await api.review(run.id);
  const issue = errorText();
  const button = el("button", {type: "button", onclick: async () => {
    button.disabled = true;
    issue.textContent = "";
    try {
      await download(await api.export(run.id), `evidence-${run.id}.json`);
    } catch (error) {
      issue.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  }}, "导出证据");
  const signing = el("div", {});
  signing.append(review ? signature(review) :
    run.archived ? empty("该批次已归档，签核只读。") :
    user.role === "reviewer" ? reviewForm(run.id, data => signing.replaceChildren(signature(data))) : empty("待复核员签署。"));
  const options = el("select", {"aria-label": "选择已完成的批次", onchange: event => {
    location.hash = `evidence/${event.target.value}`;
  }}, runs.map(item => el("option", {value: item.id, selected: item.id === run.id},
    `#${item.id} ${item.case_title}${item.archived ? "（已归档）" : ""}`)));
  return el("div", {class: "page evidence"},
    pageHeading(config.modules[3], run.case_title, button),
    issue, options,
    run.archived ? el("p", {class: "status state-archived"}, "该批次已移出值班库，凭原验收编号仍可下载。") : null,
    el("section", {class: "feature evidence-summary"}, el("div", {}, el("h2", {}, "批次判定"), el("p", {}, run.result.summary)),
      el("details", {}, el("summary", {}, "证据摘要"), el("code", {}, run.digest))),
    el("dl", {class: "metrics"}, Object.entries(run.result.metrics).map(([label, value]) =>
      el("div", {}, el("dt", {}, label), el("dd", {}, cell(value))))),
    section("业务结果明细", run.result.rows.length ? resultTable(run.result.rows) : empty("此批次无明细。")),
    section("复核签署", signing),
    archivePanel(config, user));
}
