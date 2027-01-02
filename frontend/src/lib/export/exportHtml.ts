import type { ExportSaveResponse } from "../../api/types";
import { APP_ICON_DATA_URL, prepareExportSnapshot } from "./domSnapshot";
import { buildExportFilename } from "./filename";
import { saveExportToServer } from "./saveExport";
import { EXPORT_TAB_LABELS } from "./types";
import type { ExportMetadata, ExportOptions } from "./types";

function escapeHtml(text: string): string {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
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

export function buildStandaloneHtmlDocument(
  snapshotRoot: HTMLElement,
  metadata: ExportMetadata,
  options: ExportOptions
): string {
  const css = collectDocumentCss();
  const tabLabel = EXPORT_TAB_LABELS[metadata.tab];
  const playerPart =
    !options.anonymous && metadata.playerName.trim()
      ? ` - ${metadata.playerName.trim()}`
      : "";
  const title = `mcsr-analytics | ${metadata.categoryLabel} ${tabLabel}${playerPart}`;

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
  </style>
</head>
<body class="min-h-screen bg-[#0d1117] text-slate-100 antialiased">
  <div class="export-page-shell">
    ${snapshotRoot.outerHTML}
  </div>
</body>
</html>
`;
}

export async function exportViewAsHtml(
  sourceEl: HTMLElement,
  metadata: ExportMetadata,
  options: ExportOptions
): Promise<ExportSaveResponse> {
  const snapshotRoot = prepareExportSnapshot(sourceEl, metadata, options);
  const html = buildStandaloneHtmlDocument(snapshotRoot, metadata, options);
  const blob = new Blob([html], { type: "text/html;charset=utf-8" });
  const filename = buildExportFilename(metadata, options, "html");
  return saveExportToServer(blob, filename, metadata.exportedAt, "text/html; charset=utf-8");
}
