import { useState, type Dispatch, type MutableRefObject } from "react";
import { api } from "./api";
import type { AppAction, AppState } from "./app-state";
import { useI18n } from "./i18n";

type ManualCompactionOptions = {
  state: AppState;
  dispatch: Dispatch<AppAction>;
  selectedConversationIdRef: MutableRefObject<string | null>;
  shouldFollowTranscriptRef: MutableRefObject<boolean>;
  runActive: boolean;
  archived: boolean;
};

export function useManualCompaction({ state, dispatch, selectedConversationIdRef, shouldFollowTranscriptRef, runActive, archived }: ManualCompactionOptions) {
  const { t } = useI18n();
  const [isCompacting, setIsCompacting] = useState(false);

  async function compactConversation() {
    const conversationId = state.conversation?.conversation.id;
    if (!conversationId || runActive || archived) return;
    setIsCompacting(true);
    dispatch({ type: "SET", key: "notice", value: null });
    try {
      const result = await api.compactConversation(conversationId);
      if (!result.compacted) {
        dispatch({ type: "SET", key: "notice", value: t("chat.nothingToCompact") });
        return;
      }
      shouldFollowTranscriptRef.current = true;
      const detail = await api.conversation(conversationId);
      if (selectedConversationIdRef.current === conversationId) {
        dispatch({ type: "SET_CONVERSATION", value: detail });
      }
    } catch (error) {
      dispatch({ type: "SET", key: "notice", value: (error as Error).message });
    } finally {
      setIsCompacting(false);
    }
  }

  return { compactConversation, isCompacting };
}
