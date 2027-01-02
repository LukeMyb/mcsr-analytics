import type { ExportSaveResponse } from "../../api/types";
import { APP_ICON_DATA_URL, prepareExportSnapshot } from "./domSnapshot";
import { buildExportFilename, formatExportTimestampJst } from "./filename";
import { saveExportToServer } from "./saveExport";
import { EXPORT_TAB_LABELS } from "./types";
import type {
  EmbeddedExportPayload,
  ExportMetadata,
  ExportOptions,
  ExportViewData,
} from "./types";

function escapeHtml(text: string): string {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function maskPlayerNameDeep<T>(value: T, pattern: RegExp): T {
  if (typeof value === "string") {
    return value.replace(pattern, "Player") as unknown as T;
  }
  if (Array.isArray(value)) {
    return value.map((item) => maskPlayerNameDeep(item, pattern)) as unknown as T;
  }
  if (value !== null && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      out[k] = maskPlayerNameDeep(v, pattern);
    }
    return out as T;
  }
  return value;
}

function serializeJsonForScriptTag(value: unknown): string {
  return JSON.stringify(value, null, 2)
    .replaceAll("<", "\\u003c")
    .replaceAll(">", "\\u003e")
    .replaceAll("\u2028", "\\u2028")
    .replaceAll("\u2029", "\\u2029");
}

export function buildEmbeddedExportPayload(
  metadata: ExportMetadata,
  options: ExportOptions,
  viewData: ExportViewData | null
): EmbeddedExportPayload {
  const matchedData =
    viewData &&
    viewData.kind === metadata.tab &&
    viewData.categoryId === metadata.categoryId
      ? viewData
      : null;

  let sanitizedData = matchedData;
  const trimmedPlayer = metadata.playerName.trim();
  if (options.anonymous && sanitizedData && trimmedPlayer) {
    const pattern = new RegExp(escapeRegExp(trimmedPlayer), "gi");
    sanitizedData = maskPlayerNameDeep(sanitizedData, pattern);
  }

  return {
    schemaVersion: 1,
    app: "mcsr-analytics",
    exportedAt: metadata.exportedAt.toISOString(),
    exportedAtJst: formatExportTimestampJst(metadata.exportedAt),
    anonymous: options.anonymous,
    tab: metadata.tab,
    category: {
      id: metadata.categoryId,
      label: metadata.categoryLabel,
    },
    playerName: options.anonymous ? null : trimmedPlayer || null,
    currentPbLabel: metadata.currentPbLabel,
    rangeLabel: metadata.rangeLabel,
    detailLabel: metadata.detailLabel,
    rangeFilter: metadata.rangeFilter,
    data: sanitizedData,
  };
}

export function collectDocumentCss(): string {
  const chunks: string[] = [];
  for (const sheet of Array.from(document.styleSheets)) {
    try {
      const rules = sheet.cssRules;
      if (!rules) continue;
      for (const rule of Array.from(rules)) {
        chunks.push(rule.cssText);
      }
    } catch {
      // Cross-origin stylesheets cannot be read; ignore safely.
    }
  }
  return chunks.join("\n").replace(/<\/style/gi, "<\\/style");
}

function buildEmbeddedDataToolbarHtml(jsonFilename: string, byteSize: number): string {
  const sizeLabel =
    byteSize >= 1024 * 1024
      ? `${(byteSize / (1024 * 1024)).toFixed(2)} MB`
      : byteSize >= 1024
        ? `${(byteSize / 1024).toFixed(1)} KB`
        : `${byteSize} B`;

  return `
  <section class="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-[#161b22] px-4 py-3 text-xs text-slate-300">
    <div class="flex flex-wrap items-center gap-2">
      <span class="rounded bg-sky-500/15 px-2 py-0.5 text-[11px] font-semibold text-sky-300 ring-1 ring-sky-500/35">JSON 埋め込み済み</span>
      <span class="text-[11px] text-slate-400">実データ（<code class="text-slate-200">#mcsr-export-data</code> / ${escapeHtml(sizeLabel)}）をこの HTML に同梱しています</span>
    </div>
    <div class="flex items-center gap-2">
      <button type="button" id="mcsr-copy-json-btn" class="export-html-action rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-200 transition hover:border-emerald-500/50 hover:text-emerald-200">JSON をコピー</button>
      <button type="button" id="mcsr-download-json-btn" data-filename="${escapeHtml(jsonFilename)}" class="export-html-action rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200">JSON をダウンロード</button>
    </div>
  </section>
  <script>
    (function () {
      var dataEl = document.getElementById('mcsr-export-data');
      var copyBtn = document.getElementById('mcsr-copy-json-btn');
      var dlBtn = document.getElementById('mcsr-download-json-btn');
      if (!dataEl) return;
      function getRawJson() {
        try {
          return JSON.stringify(JSON.parse(dataEl.textContent || '{}'), null, 2);
        } catch (e) {
          return dataEl.textContent || '';
        }
      }
      if (copyBtn) {
        copyBtn.addEventListener('click', function () {
          var text = getRawJson();
          function showCopied() {
            var orig = copyBtn.textContent;
            copyBtn.textContent = 'コピーしました';
            setTimeout(function () { copyBtn.textContent = orig; }, 1800);
          }
          function fallbackCopy() {
            var ta = document.createElement('textarea');
            ta.value = text;
            ta.style.position = 'fixed';
            ta.style.left = '-9999px';
            document.body.appendChild(ta);
            ta.select();
            try {
              if (document.execCommand('copy')) showCopied();
            } finally {
              ta.remove();
            }
          }
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(showCopied).catch(fallbackCopy);
          } else {
            fallbackCopy();
          }
        });
      }
      if (dlBtn) {
        dlBtn.addEventListener('click', function () {
          var text = getRawJson();
          var blob = new Blob([text], { type: 'application/json;charset=utf-8' });
          var url = URL.createObjectURL(blob);
          var a = document.createElement('a');
          a.href = url;
          a.download = dlBtn.getAttribute('data-filename') || 'mcsr-export.json';
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
        });
      }
    })();
  </script>`;
}

export function buildStandaloneHtmlDocument(
  snapshotRoot: HTMLElement,
  metadata: ExportMetadata,
  options: ExportOptions,
  viewData: ExportViewData | null = null,
  baseFilename?: string
): string {
  const css = collectDocumentCss();
  const tabLabel = EXPORT_TAB_LABELS[metadata.tab];
  const playerPart =
    !options.anonymous && metadata.playerName.trim()
      ? ` - ${metadata.playerName.trim()}`
      : "";
  const title = `mcsr-analytics | ${metadata.categoryLabel} ${tabLabel}${playerPart}`;

  let embeddedBlock = "";
  if (options.embedJsonInHtml) {
    const payload = buildEmbeddedExportPayload(metadata, options, viewData);
    const serialized = serializeJsonForScriptTag(payload);
    const byteSize = new TextEncoder().encode(serialized).byteLength;
    const jsonFilename = (baseFilename ?? buildExportFilename(metadata, options, "html")).replace(
      /\.html$/i,
      ".json"
    );
    embeddedBlock = `
  <script id="mcsr-export-data" type="application/json">
${serialized}
  </script>${buildEmbeddedDataToolbarHtml(jsonFilename, byteSize)}`;
  }

  return `<!DOCTYPE html>
<html lang="ja" class="dark" style="color-scheme: dark;">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <link rel="icon" type="image/svg+xml" href="${APP_ICON_DATA_URL}" />
  <title>${escapeHtml(title)}</title>
  <style>
${css}
    html, body {
      margin: 0;
      padding: 0;
      background-color: #0d1117;
      color: #e6edf3;
    }
    .export-page-shell {
      max-width: 80rem;
      margin: 0 auto;
      padding: 1.5rem 1rem 2.5rem;
    }
    /* 静的HTMLでは操作系コントロールのポインタを抑制 */
    button, select, input {
      pointer-events: none;
    }
    .export-html-action {
      pointer-events: auto;
      cursor: pointer;
    }
  </style>
</head>
<body class="min-h-screen bg-[#0d1117] text-slate-100 antialiased">
  <div class="export-page-shell">
    ${snapshotRoot.outerHTML}${embeddedBlock}
  </div>
</body>
</html>
`;
}

export async function exportViewAsHtml(
  sourceEl: HTMLElement,
  metadata: ExportMetadata,
  options: ExportOptions,
  viewData: ExportViewData | null = null
): Promise<ExportSaveResponse> {
  const snapshotRoot = prepareExportSnapshot(sourceEl, metadata, options);
  const filename = buildExportFilename(metadata, options, "html");
  const html = buildStandaloneHtmlDocument(snapshotRoot, metadata, options, viewData, filename);
  const blob = new Blob([html], { type: "text/html;charset=utf-8" });
  return saveExportToServer(blob, filename, metadata.exportedAt, "text/html; charset=utf-8");
}
