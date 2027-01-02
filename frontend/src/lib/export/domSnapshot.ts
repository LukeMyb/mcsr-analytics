import * as echarts from "echarts";
import { formatExportTimestampJst } from "./filename";
import { EXPORT_TAB_LABELS } from "./types";
import type { ExportMetadata, ExportOptions } from "./types";

const APP_ICON_SVG = `<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">
  <rect x="2" y="2" width="60" height="60" rx="14" fill="#10b981" fill-opacity="0.16" stroke="#10b981" stroke-opacity="0.4" stroke-width="2"/>
  <g transform="translate(16 16) scale(1.3333)" fill="none" stroke="#34d399" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
    <path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/>
  </g>
</svg>`;

export const APP_ICON_DATA_URL = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(APP_ICON_SVG)}`;

function createChartImage(dataUrl: string, widthPx: number, heightPx: number): HTMLImageElement {
  const img = document.createElement("img");
  img.src = dataUrl;
  img.alt = "Chart";
  img.decoding = "sync";
  img.style.display = "block";
  img.style.width = widthPx > 0 ? `${widthPx}px` : "100%";
  img.style.height = heightPx > 0 ? `${heightPx}px` : "100%";
  img.style.maxWidth = "100%";
  img.style.objectFit = "contain";
  return img;
}

function syncChartsAndCanvases(sourceRoot: HTMLElement, cloneRoot: HTMLElement): void {
  const sourceEls = [sourceRoot, ...Array.from(sourceRoot.querySelectorAll<HTMLElement>("*"))];
  const cloneEls = [cloneRoot, ...Array.from(cloneRoot.querySelectorAll<HTMLElement>("*"))];
  const count = Math.min(sourceEls.length, cloneEls.length);

  const handledCanvases = new Set<HTMLCanvasElement>();

  // 1. ECharts コンテナを検出し、高解像度 PNG (pixelRatio: 2) の <img> に差し替える
  for (let i = 0; i < count; i += 1) {
    const srcEl = sourceEls[i];
    const clnEl = cloneEls[i];
    if (!srcEl || !clnEl) continue;

    const instance = echarts.getInstanceByDom(srcEl);
    if (!instance) continue;

    try {
      const rect = srcEl.getBoundingClientRect();
      const dataUrl = instance.getDataURL({
        type: "png",
        pixelRatio: 2,
        excludeComponents: ["toolbox"],
      });
      if (dataUrl) {
        for (const c of srcEl.querySelectorAll("canvas")) {
          handledCanvases.add(c);
        }
        clnEl.replaceChildren(createChartImage(dataUrl, rect.width, rect.height));
        clnEl.removeAttribute("_echarts_instance_");
      }
    } catch {
      // fallback to per-canvas conversion below
    }
  }

  // 2. ECharts 以外の残存 <canvas> をフォールバック変換
  const sourceCanvases = Array.from(sourceRoot.querySelectorAll("canvas"));
  const cloneCanvases = Array.from(cloneRoot.querySelectorAll("canvas"));
  const canvasCount = Math.min(sourceCanvases.length, cloneCanvases.length);

  for (let i = 0; i < canvasCount; i += 1) {
    const srcCanvas = sourceCanvases[i];
    const clnCanvas = cloneCanvases[i];
    if (!srcCanvas || !clnCanvas || handledCanvases.has(srcCanvas)) continue;

    try {
      const rect = srcCanvas.getBoundingClientRect();
      const dataUrl = srcCanvas.toDataURL("image/png");
      const img = createChartImage(dataUrl, rect.width, rect.height);
      clnCanvas.replaceWith(img);
    } catch {
      // ignore tainted canvas
    }
  }
}

function syncResponsiveSvgs(sourceRoot: HTMLElement, cloneRoot: HTMLElement): void {
  const srcSvgs = Array.from(sourceRoot.querySelectorAll("svg"));
  const clnSvgs = Array.from(cloneRoot.querySelectorAll("svg"));
  const count = Math.min(srcSvgs.length, clnSvgs.length);

  for (let i = 0; i < count; i += 1) {
    const src = srcSvgs[i];
    const cln = clnSvgs[i];
    if (!src || !cln) continue;
    const viewBox = src.getAttribute("viewBox");
    if (!viewBox) continue;
    const rect = src.getBoundingClientRect();
    // 大型のインライングラフ SVG が foreignObject 内で高さ潰れしないよう aspect-ratio を保持
    if (rect.width >= 200 && rect.height > 0 && !cln.getAttribute("height")) {
      const parts = viewBox.trim().split(/[\s,]+/).map(Number);
      if (parts.length === 4 && parts[2] > 0 && parts[3] > 0 && !cln.style.aspectRatio) {
        cln.style.aspectRatio = `${parts[2]} / ${parts[3]}`;
      }
    }
  }
}

function syncFormValues(sourceRoot: HTMLElement, cloneRoot: HTMLElement): void {
  const srcInputs = sourceRoot.querySelectorAll("input");
  const clnInputs = cloneRoot.querySelectorAll("input");
  for (let i = 0; i < Math.min(srcInputs.length, clnInputs.length); i += 1) {
    const src = srcInputs[i];
    const cln = clnInputs[i];
    if (!src || !cln) continue;
    if (src.type === "checkbox" || src.type === "radio") {
      cln.checked = src.checked;
      if (src.checked) {
        cln.setAttribute("checked", "");
      } else {
        cln.removeAttribute("checked");
      }
    } else {
      cln.value = src.value;
      cln.setAttribute("value", src.value);
    }
  }

  const srcSelects = sourceRoot.querySelectorAll("select");
  const clnSelects = cloneRoot.querySelectorAll("select");
  for (let i = 0; i < Math.min(srcSelects.length, clnSelects.length); i += 1) {
    const src = srcSelects[i];
    const cln = clnSelects[i];
    if (!src || !cln) continue;
    cln.value = src.value;
    for (let j = 0; j < cln.options.length; j += 1) {
      const opt = cln.options[j];
      if (!opt) continue;
      if (j === src.selectedIndex) {
        opt.setAttribute("selected", "");
      } else {
        opt.removeAttribute("selected");
      }
    }
  }

  const srcTextareas = sourceRoot.querySelectorAll("textarea");
  const clnTextareas = cloneRoot.querySelectorAll("textarea");
  for (let i = 0; i < Math.min(srcTextareas.length, clnTextareas.length); i += 1) {
    const src = srcTextareas[i];
    const cln = clnTextareas[i];
    if (!src || !cln) continue;
    cln.value = src.value;
    cln.textContent = src.value;
  }
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function maskPlayerNameInClone(root: HTMLElement, playerName: string): void {
  const trimmed = playerName.trim();
  if (!trimmed) return;
  const pattern = new RegExp(escapeRegExp(trimmed), "gi");
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let node: Node | null = walker.nextNode();
  while (node) {
    if (node.nodeValue && pattern.test(node.nodeValue)) {
      pattern.lastIndex = 0;
      node.nodeValue = node.nodeValue.replace(pattern, "Player");
    }
    node = walker.nextNode();
  }
}

function createMetaChip(label: string, value: string): HTMLDivElement {
  const chip = document.createElement("div");
  chip.className =
    "inline-flex max-w-full items-center gap-1.5 rounded-md border border-slate-800 bg-slate-900/80 px-2.5 py-1 text-xs";

  const labelSpan = document.createElement("span");
  labelSpan.className = "shrink-0 whitespace-nowrap text-slate-400";
  labelSpan.textContent = label;

  const valueSpan = document.createElement("span");
  valueSpan.className = "whitespace-nowrap font-medium text-slate-100 tabular-nums";
  valueSpan.textContent = value;

  chip.append(labelSpan, valueSpan);
  return chip;
}

export function buildExportMetaHeader(
  metadata: ExportMetadata,
  options: ExportOptions
): HTMLElement {
  const header = document.createElement("section");
  header.className =
    "rounded-xl border border-slate-800 bg-[#161b22] px-4 py-3.5 text-slate-100";

  const topRow = document.createElement("div");
  topRow.className = "flex flex-wrap items-center justify-between gap-2";

  const titleGroup = document.createElement("div");
  titleGroup.className = "flex flex-wrap items-center gap-2.5";

  const logo = document.createElement("img");
  logo.src = APP_ICON_DATA_URL;
  logo.alt = "mcsr-analytics";
  logo.className = "h-7 w-7 shrink-0 rounded-lg object-cover shadow-sm";

  const brand = document.createElement("span");
  brand.className = "shrink-0 whitespace-nowrap text-sm font-bold tracking-tight text-slate-100";
  brand.textContent = "mcsr-analytics";

  const catBadge = document.createElement("span");
  catBadge.className =
    "shrink-0 whitespace-nowrap rounded-md bg-emerald-500/20 px-2 py-0.5 text-xs font-semibold text-emerald-300 ring-1 ring-emerald-500/40";
  catBadge.textContent = metadata.categoryLabel;

  const tabBadge = document.createElement("span");
  tabBadge.className =
    "shrink-0 whitespace-nowrap rounded-md bg-slate-800 px-2 py-0.5 text-xs font-medium text-slate-200";
  tabBadge.textContent = EXPORT_TAB_LABELS[metadata.tab];

  titleGroup.append(logo, brand, catBadge, tabBadge);

  if (metadata.currentPbLabel) {
    const pbBadge = document.createElement("span");
    pbBadge.className =
      "shrink-0 whitespace-nowrap rounded-md bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-300 ring-1 ring-amber-500/35 tabular-nums";
    pbBadge.textContent = `PB ${metadata.currentPbLabel}`;
    titleGroup.append(pbBadge);
  }

  if (options.anonymous) {
    const anonBadge = document.createElement("span");
    anonBadge.className =
      "shrink-0 whitespace-nowrap rounded-md bg-violet-500/20 px-2 py-0.5 text-[11px] font-medium text-violet-200 ring-1 ring-violet-500/40";
    anonBadge.textContent = "匿名モード";
    titleGroup.append(anonBadge);
  }

  const timestamp = document.createElement("div");
  timestamp.className = "shrink-0 whitespace-nowrap text-[11px] text-slate-400 tabular-nums";
  timestamp.textContent = `出力日時: ${formatExportTimestampJst(metadata.exportedAt)}`;

  topRow.append(titleGroup, timestamp);

  const metaRow = document.createElement("div");
  metaRow.className = "mt-2.5 flex flex-wrap items-center gap-2";

  const playerLabel = options.anonymous
    ? "匿名プレイヤー"
    : metadata.playerName.trim() || "";
  if (playerLabel) {
    metaRow.append(createMetaChip("プレイヤー", playerLabel));
  }
  if (metadata.rangeLabel) {
    metaRow.append(createMetaChip("対象範囲", metadata.rangeLabel));
  }
  if (metadata.detailLabel) {
    metaRow.append(createMetaChip("条件", metadata.detailLabel));
  }

  if (metaRow.childElementCount > 0) {
    header.append(topRow, metaRow);
  } else {
    header.append(topRow);
  }
  return header;
}

export function prepareExportSnapshot(
  sourceEl: HTMLElement,
  metadata: ExportMetadata,
  options: ExportOptions
): HTMLDivElement {
  const clonedContent = sourceEl.cloneNode(true) as HTMLElement;

  // 1. 元のDOMと1対1対応している間にチャート・SVG・フォーム値を同期
  syncChartsAndCanvases(sourceEl, clonedContent);
  syncResponsiveSvgs(sourceEl, clonedContent);
  syncFormValues(sourceEl, clonedContent);

  // 2. 不要なUI要素を除去
  for (const el of clonedContent.querySelectorAll("[data-export-ignore]")) {
    el.remove();
  }

  // 3. オプションによるセクションのON/OFF
  if (!options.includeActivityTables) {
    for (const el of clonedContent.querySelectorAll('[data-export-section="activity-tables"]')) {
      el.remove();
    }
  }
  if (!options.includeTargetSettings) {
    for (const el of clonedContent.querySelectorAll('[data-export-section="target-settings"]')) {
      el.remove();
    }
  }

  // 4. 匿名モード時は機微要素の除去およびプレイヤー名のマスク
  if (options.anonymous) {
    for (const el of clonedContent.querySelectorAll("[data-export-sensitive]")) {
      el.remove();
    }
    maskPlayerNameInClone(clonedContent, metadata.playerName);
  }

  const root = document.createElement("div");
  root.className = "space-y-4 bg-[#0d1117] text-slate-100";
  root.append(buildExportMetaHeader(metadata, options), clonedContent);
  return root;
}
