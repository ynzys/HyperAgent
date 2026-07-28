export type OrderWriteRequest<T> = {
  write: () => Promise<T>;
  reconcile: () => Promise<T>;
  onCommit: (value: T) => void;
  onError: (error: unknown) => void;
};

/** Serializes writes and applies only the newest result for one ordered list. */
export class LatestOrderWriteQueue<T> {
  private latestVersion = 0;
  private tail: Promise<void> = Promise.resolve();

  submit(request: OrderWriteRequest<T>): Promise<void> {
    const version = ++this.latestVersion;
    const run = async () => {
      try {
        const saved = await request.write();
        if (version === this.latestVersion) request.onCommit(saved);
      } catch (error) {
        if (version !== this.latestVersion) return;
        try {
          const reconciled = await request.reconcile();
          if (version !== this.latestVersion) return;
          request.onCommit(reconciled);
        } catch (reconcileError) {
          if (version !== this.latestVersion) return;
          request.onError(reconcileError);
          return;
        }
        request.onError(error);
      }
    };

    const queued = this.tail.then(run, run);
    this.tail = queued;
    return queued;
  }
}
