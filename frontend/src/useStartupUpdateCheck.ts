import { useEffect, useState } from "react";
import { isTauri } from "@tauri-apps/api/core";
import { check, type Update } from "@tauri-apps/plugin-updater";

export function useStartupUpdateCheck(): Update | null {
  const [update, setUpdate] = useState<Update | null>(null);
  useEffect(() => {
    if (!isTauri()) return;
    const timer = setTimeout(() => {
      void check()
        .then((next) => { if (next) setUpdate(next); })
        .catch(() => {
          // Startup update checks are best-effort and must not interrupt the workspace.
        });
    }, 3000);
    return () => clearTimeout(timer);
  }, []);
  return update;
}
