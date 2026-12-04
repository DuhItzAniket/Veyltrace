// The document title per page (audit W-20): browser tabs, history, the window list and screen readers
// tell pages apart, e.g. "Run 1e88fc79 · CONFIRMED · Veyltrace" or "Help · Veyltrace".
import { useEffect } from "react";

export const APP_TITLE = "Veyltrace";

/** "<page> · Veyltrace", or the product name alone for an empty page name. */
export function documentTitle(page: string): string {
  const name = page.trim();
  return name === "" ? APP_TITLE : `${name} · ${APP_TITLE}`;
}

/** Sets the document title while the calling page is on screen. */
export function useDocumentTitle(page: string): void {
  useEffect(() => {
    document.title = documentTitle(page);
  }, [page]);
}
