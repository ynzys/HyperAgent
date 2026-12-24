import { useCallback, useEffect, useRef, useState } from "react";
import { api, type ComponentInstallation, type ComponentStatus } from "./api";
import { subscribeComponentInstallation } from "./component-events";
import { IS_WEB_MODE } from "./product";

const ACTIVE_STATES = new Set(["preparing", "downloading", "verifying", "extracting", "probing"]);

export function useComponentInstallation() {
  const [installation, setInstallation] = useState<ComponentInstallation | null>(null);
  const aliveRef = useRef(true);

  useEffect(() => {
    if (IS_WEB_MODE) return;
    aliveRef.current = true;
    const unsubscribe = subscribeComponentInstallation((next) => {
      if (aliveRef.current) setInstallation(next);
    });
    void api.components()
      .then((status) => { if (aliveRef.current) setInstallation(status.installation ?? null); })
      .catch(() => undefined);
    return () => {
      aliveRef.current = false;
      unsubscribe();
    };
  }, []);

  useEffect(() => {
    if (IS_WEB_MODE || !installation || !ACTIVE_STATES.has(installation.state)) return;
    const timer = window.setInterval(() => {
      void api.components()
        .then((status) => { if (aliveRef.current) setInstallation(status.installation ?? null); })
        .catch(() => undefined);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [installation?.id, installation?.state]);

  const applyStatus = useCallback((status: ComponentStatus) => {
    setInstallation(status.installation ?? null);
  }, []);
  const install = useCallback(async () => {
    applyStatus(await api.installBrowser());
  }, [applyStatus]);
  const cancel = useCallback(async () => {
    applyStatus(await api.cancelComponentInstall());
  }, [applyStatus]);

  return { installation, install, cancel };
}
