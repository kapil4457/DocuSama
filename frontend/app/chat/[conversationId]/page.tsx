"use client";

import { memo, Suspense, use, useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import dynamic from "next/dynamic";
import Link from "next/link";
import {
    Plug,
  ArrowDown,
  Check,
  ChevronDown,
  Copy,
  FileText,
  Loader2,
  Send,
  Square,
  Sparkles,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogClose,
} from "@/components/ui/dialog";
import { getUser, useAuthState } from "@/lib/auth";
import {
  deleteConversation,
  getMessages,
  listConversations,
  listGlobalDocuments,
  listWorkspaceDocuments,
  streamChatMessage,
  type AgentStep,
  type ChatMessageDTO,
  type DocumentOption,
} from "@/lib/chat";
import { useToastHelpers } from "@/components/ui/toast";
import { SourcesDialog, type SourcesDialogState } from "@/components/chat/sources-dialog";

// Markdown (micromark stack) is only needed once an answer renders —
// keep it out of the initial route bundle.
const Markdown = dynamic(() =>
  import("@/components/chat/markdown").then((m) => m.Markdown)
);

export default function ConversationPage({
  params,
}: PageProps<"/chat/[conversationId]">) {
  return (
    <Suspense
      fallback={
        <div className="flex flex-1 items-center justify-center">
          <Loader2 className="size-6 animate-spin text-zinc-400" />
        </div>
      }
    >
      <ConversationPageContent params={params} />
    </Suspense>
  );
}

function ConversationPageContent({
  params,
}: {
  params: Promise<{ conversationId: string }>;
}) {
  const { conversationId } = use(params);
  return <ConversationInner key={conversationId} conversationId={conversationId} />;
}

function ConversationInner({ conversationId }: { conversationId: string }) {
  const router = useRouter();
  const { ready } = useAuthState();
  const inputRef = useRef<HTMLInputElement>(null);
  const streamAbortRef = useRef<AbortController | null>(null);
  const sendingRef = useRef(false);

  const [messages, setMessages] = useState<ChatMessageDTO[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  // Bumped by the load-error "Try again" button to re-run the load effect.
  const [retryToken, setRetryToken] = useState(0);
  const [pending, setPending] = useState(false);
  const [input, setInput] = useState("");
  const [docOptions, setDocOptions] = useState<DocumentOption[] | null>(null);
  const [docFilterOpen, setDocFilterOpen] = useState(false);
  const [selectedDocIds, setSelectedDocIds] = useState<Set<string>>(new Set());
  const [sourcesState, setSourcesState] = useState<SourcesDialogState>(null);
  const [conversationScope, setConversationScope] = useState<{
    workspaceId: string | null;
    title: string;
  } | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  // Realtime agentic trail (thinking timeline): live during streaming,
  // persisted per answer message afterwards.
  const stepsRef = useRef<AgentStep[]>([]);
  const [liveSteps, setLiveSteps] = useState<AgentStep[]>([]);
  const [liveThinkingOpen, setLiveThinkingOpen] = useState(false);
  const [liveAnswer, setLiveAnswer] = useState("");
  // Streaming draft buffer: SSE frames append here and flush to state at
  // most once per animation frame, so long streams don't re-parse markdown
  // per token.
  const draftRef = useRef("");
  const draftRafRef = useRef(0);
  const [stepsByMessage, setStepsByMessage] = useState<Record<string, AgentStep[]>>({});
  const [openThinking, setOpenThinking] = useState<Record<string, boolean>>({});
  const { success, error: toastError } = useToastHelpers();

  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort();
      streamAbortRef.current = null;
    };
  }, [conversationId]);

  // Chat owns the viewport (see body.chat-shell in globals.css): the
  // thread scrolls internally; the document itself never scrolls, so the
  // navbar + thread + footer column is exactly 100dvh.
  useEffect(() => {
    document.body.classList.add("chat-shell");
    return () => document.body.classList.remove("chat-shell");
  }, []);

  const handleDelete = async () => {
    setDeleting(true);
    streamAbortRef.current?.abort();
    try {
      const res = await deleteConversation(conversationId);
      success("Conversation deleted", res.message);
      router.push("/chat");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to delete conversation";
      toastError("Failed", msg);
    } finally {
      setDeleting(false);
    }
  };

  const toggleThinking = useCallback((id: string) => {
    setOpenThinking((prev) => ({ ...prev, [id]: !prev[id] }));
  }, []);

  useEffect(() => {
    if (!ready) return; // wait for localStorage hydration before guarding
    // Read the store directly instead of depending on the user object:
    // identity changes on every token refresh would otherwise reload
    // (and clobber) the thread mid-turn.
    if (!getUser()) {
      router.replace("/login");
      return;
    }
    let cancelled = false;
    getMessages(conversationId)
      .then(async (res) => {
        if (cancelled) return;
        setMessages(res.messages);
        // Conversation scope/title come from the conversations list normally;
        // the messages payload doesn't include them, so fetch the list once
        // for the header. Failure is non-fatal.
        try {
          const list = await listConversations();
          if (cancelled) return;
          const convo = list.conversations.find((c) => c.id === conversationId);
          if (convo) {
            setConversationScope({ workspaceId: convo.workspace_id, title: convo.title });
          }
        } catch {
          // non-fatal
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setLoadError(err instanceof Error ? err.message : "Failed to load conversation");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [ready, conversationId, router, retryToken]);

  const scope = conversationScope?.workspaceId ?? null;

  // Document options for the filter (scope-aware).
  useEffect(() => {
    if (conversationScope === null) return;
    let cancelled = false;
    (scope ? listWorkspaceDocuments(scope) : listGlobalDocuments())
      .then((res) => {
        if (!cancelled) setDocOptions(res.documents);
      })
      .catch(() => {
        if (!cancelled) setDocOptions([]);
      });
    return () => {
      cancelled = true;
    };
  }, [scope, conversationScope]);

  const containerRef = useRef<HTMLDivElement>(null);
  // "Stick to bottom": true while the user is at (or near) the bottom of the
  // message list — new messages auto-scroll; scrolled-up users get a
  // "response ready" pill instead of a forced scroll.
  const stickToBottomRef = useRef(true);
  // Set while a programmatic scroll is animating; its intermediate scroll
  // events must not be mistaken for the user scrolling away, or live
  // frames arriving mid-animation would de-pin the view.
  const programmaticScrollRef = useRef(false);
  const didInitialScroll = useRef(false);
  const [showJumpToLatest, setShowJumpToLatest] = useState(false);

  const scrollToBottom = useCallback((smooth = true) => {
    const el = containerRef.current;
    if (!el) return;
    programmaticScrollRef.current = true;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  }, []);

  const handleScroll = useCallback(() => {
    const el = containerRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    if (programmaticScrollRef.current) {
      // Our own scroll: keep pinning until it lands at the bottom, then
      // resume letting user scrolls control the stickiness.
      if (atBottom) programmaticScrollRef.current = false;
      stickToBottomRef.current = true;
      return;
    }
    stickToBottomRef.current = atBottom;
    if (atBottom) setShowJumpToLatest(false);
  }, []);

  const jumpToLatest = useCallback(() => {
    stickToBottomRef.current = true;
    setShowJumpToLatest(false);
    scrollToBottom(true);
  }, [scrollToBottom]);

  useEffect(() => {
    if (messages === null) return;
    if (!didInitialScroll.current) {
      // Initial load: avatars/markdown settle async — scroll instantly now
      // and again after the next paint so the last message is fully visible.
      didInitialScroll.current = true;
      stickToBottomRef.current = true;
      requestAnimationFrame(() => {
        scrollToBottom(false);
        requestAnimationFrame(() => scrollToBottom(false));
      });
    } else if (stickToBottomRef.current) {
      scrollToBottom();
    }
  }, [messages, scrollToBottom]);

  useEffect(() => {
    if (!liveAnswer || !stickToBottomRef.current) return;
    requestAnimationFrame(() => scrollToBottom(false));
  }, [liveAnswer, scrollToBottom]);

  // Flushes the streaming draft at most once per animation frame.
  const clearDraft = useCallback(() => {
    draftRef.current = "";
    if (draftRafRef.current) {
      cancelAnimationFrame(draftRafRef.current);
      draftRafRef.current = 0;
    }
    setLiveAnswer("");
  }, []);

  const handleSend = async () => {
    const query = input.trim();
    if (!query || pending || sendingRef.current) return;
    sendingRef.current = true;
    setInput("");
    setPending(true);
    // The user just initiated a turn — snap to the bottom and stay there so
    // their question and the incoming answer are always in view.
    stickToBottomRef.current = true;
    setShowJumpToLatest(false);
    const localId = `local-${Date.now()}`;
    setMessages((prev) => [
      ...(prev ?? []),
      {
        id: localId,
        role: "user",
        category: "query",
        content: query,
        citations: null,
        metadata: null,
        intent: null,
        needs_info: null,
        prompt_tokens: null,
        completion_tokens: null,
        latency_ms: null,
        model: null,
        provider: null,
        status: "complete",
        created_at: new Date().toISOString(),
      },
    ]);
    scrollToBottom();
    // Realtime agentic trail: events stream in via SSE; the collected list is
    // attached to the answer message so the timeline stays inspectable.
    stepsRef.current = [];
    setLiveSteps([]);
    setLiveThinkingOpen(false);
    const streamController = new AbortController();
    streamAbortRef.current = streamController;
    try {
      const res = await streamChatMessage(
        conversationId,
        query,
        selectedDocIds.size ? [...selectedDocIds] : undefined,
        (step) => {
          stepsRef.current = [...stepsRef.current, step];
          setLiveSteps(stepsRef.current);
        },
        (content) => {
          // Append to the buffer and schedule a display-rate flush.
          draftRef.current = content === null ? "" : draftRef.current + content;
          if (!draftRafRef.current) {
            draftRafRef.current = requestAnimationFrame(() => {
              draftRafRef.current = 0;
              setLiveAnswer(draftRef.current);
            });
          }
        },
        streamController.signal,
      );
      // The local optimistic user message is replaced by the server history
      // on next load; append the authoritative answer from the response.
      // (Retrieval audit rows stay server-side for support; the end-user
      // UI renders only queries and answers.)
      setMessages((prev) => [
        // Keep the optimistic user message, adopting the server's id so it
        // matches a future history reload.
        ...(prev ?? []).map((m) => (m.id === localId ? { ...m, id: res.user_message_id } : m)),
        res.answer,
      ]);
      // Attach the streamed trail to the answer (persisted in the answer's
      // metadata too, so it survives reloads).
      if (stepsRef.current.length > 0) {
        setStepsByMessage((prev) => ({ ...prev, [res.answer.id]: stepsRef.current }));
        setOpenThinking((prev) => ({ ...prev, [res.answer.id]: false }));
      }
      setLiveSteps([]);
      setLiveThinkingOpen(false);
      clearDraft();
      if (stickToBottomRef.current) {
        scrollToBottom();
      } else {
        // The user scrolled up while the answer was generating — surface a
        // "response ready" pill instead of yanking them to the bottom.
        setShowJumpToLatest(true);
      }
    } catch (err) {
      if (streamController.signal.aborted) {
        // "Stop generating" (or conversation switch). The backend registers
        // the turn before generation, so reconcile with the authoritative
        // history — but only when this instance still owns the stream (a
        // keyed remount nulls streamAbortRef before aborting).
        if (streamAbortRef.current === streamController) {
          try {
            const res = await getMessages(conversationId);
            setMessages(res.messages);
          } catch {
            // keep the optimistic state; nothing was lost visually
          }
        }
        return;
      }
      // Surface the error to the user immediately — clear the thinking
      // timeline, show the message, then reload authoritative history.
      const msg = err instanceof Error ? err.message : "Failed to send";
      setLiveSteps([]);
      setLiveThinkingOpen(false);
      clearDraft();
      toastError("Generation failed", msg);
      let persisted = false;
      try {
        const res = await getMessages(conversationId);
        setMessages(res.messages);
        persisted = res.messages.some(
          (m) => m.role === "user" && m.content.trim() === query
        );
      } catch {
        // Keep the optimistic state; the toast above carries the error.
      }
      // Restore the prompt unless the server actually stored it, so a
      // failed send never eats the user's text.
      if (!persisted) {
        setInput((prev) => (prev.trim() ? prev : query));
      }
    } finally {
      sendingRef.current = false;
      if (streamAbortRef.current === streamController) {
        streamAbortRef.current = null;
        setPending(false);
        setLiveSteps([]);
        setLiveThinkingOpen(false);
        clearDraft();
        inputRef.current?.focus();
      }
    }
  };

  if (loadError && messages === null) {
    return (
      <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-8">
        <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950/40 dark:text-red-400">
          {loadError}
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
          <Button
            variant="outline"
            size="sm"
            className="cursor-pointer"
            onClick={() => {
              setLoadError(null);
              setRetryToken((t) => t + 1);
            }}
          >
            Try again
          </Button>
          <Link href="/chat" className="text-zinc-500 underline">
            Back to conversations
          </Link>
        </div>
      </main>
    );
  }

  if (messages === null) {
    // History is still loading: show a spinner, not the welcome screen —
    // the empty state would flash misleadingly and, worse, leave the
    // composer live so a send could be clobbered by the history load.
    return (
      <main className="flex flex-1 items-center justify-center px-4 py-24">
        <Loader2 className="size-6 animate-spin text-zinc-400" aria-hidden />
        <span className="sr-only" role="status">
          Loading conversation…
        </span>
      </main>
    );
  }

  const visible = messages;

  return (
    <main className="mx-auto flex h-full w-full max-w-3xl flex-col overflow-hidden px-4 pb-4 pt-6">
      <header className="mb-4 flex items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h1 className="truncate text-lg font-semibold tracking-tight text-zinc-950 dark:text-zinc-50">
            {conversationScope?.title ?? "Conversation"}
          </h1>
          <p className="truncate text-xs text-zinc-500">
            {conversationScope === null
              ? "Loading documents…"
              : conversationScope.workspaceId
                ? "Workspace documents + global"
                : "Global documents"}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            size="sm"
            aria-label="Delete conversation"
            className="cursor-pointer text-zinc-500 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/40 dark:hover:text-red-400"
            onClick={() => setDeleteOpen(true)}
          >
            <Trash2 className="size-4" />
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="cursor-pointer"
            aria-expanded={docFilterOpen}
            aria-controls="doc-filter-panel"
            onClick={() => setDocFilterOpen((v) => !v)}
          >
            <SlidersHorizontal className="size-4" />
            Documents
            {selectedDocIds.size > 0 && (
              <Badge className="bg-zinc-950 text-zinc-50 dark:bg-zinc-100 dark:text-zinc-950">
                {selectedDocIds.size}
              </Badge>
            )}
          </Button>
        </div>
      </header>

      <Dialog open={deleteOpen} onOpenChange={(v) => !v && setDeleteOpen(false)}>
        <DialogHeader>
          <DialogTitle>Delete conversation</DialogTitle>
          <DialogDescription>
            This permanently deletes this conversation and its entire message
            history. This cannot be undone.
          </DialogDescription>
        </DialogHeader>
        <DialogClose onClose={() => setDeleteOpen(false)} />
        <div className="flex justify-end gap-2 pt-1">
          <Button variant="outline" onClick={() => setDeleteOpen(false)} className="cursor-pointer">
            Cancel
          </Button>
          <Button
            variant="destructive"
            onClick={handleDelete}
            disabled={deleting}
            className="cursor-pointer disabled:cursor-not-allowed"
          >
            {deleting && <Loader2 className="size-4 animate-spin" />}
            {deleting ? "Deleting…" : "Delete"}
          </Button>
        </div>
      </Dialog>

      {docFilterOpen && (
        <DocumentFilter
          options={docOptions}
          selected={selectedDocIds}
          onToggle={(id) =>
            setSelectedDocIds((prev) => {
              const next = new Set(prev);
              if (next.has(id)) next.delete(id);
              else next.add(id);
              return next;
            })
          }
          onClear={() => setSelectedDocIds(new Set())}
        />
      )}

      <div
        ref={containerRef}
        onScroll={handleScroll}
        role="log"
        aria-label="Conversation messages"
        tabIndex={0}
        className="scrollbar-slim min-h-0 flex-1 space-y-4 overflow-y-auto py-2 pr-1.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-950/20 dark:focus-visible:ring-zinc-300/20"
      >
        {visible.length === 0 && !pending && (
          <div className="mt-16 flex flex-col items-center gap-3 text-center">
            <Sparkles className="size-8 text-zinc-300 dark:text-zinc-700" />
            <p className="text-sm text-zinc-500">
              Hi, I&apos;m Dox — ask me anything about your documents.
              Answers are grounded in the latest available versions with
              citations.
            </p>
          </div>
        )}

        {visible.map((m) => {
          // Retrieval audit rows and agentic tool interactions stay in the
          // database for support, but are not rendered — the end-user UI
          // stays clean.
          if (m.category === "retrieval" || m.category === "tool_call" || m.category === "tool_result") {
            return null;
          }

          if (m.role === "user") {
            return (
              <div key={m.id} className="flex justify-end">
                <div className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-zinc-950 px-4 py-2.5 text-sm break-words text-zinc-50 animate-in rise-in-sm duration-300 ease-out-soft [content-visibility:auto] dark:bg-zinc-100 dark:text-zinc-950">
                  {m.content}
                </div>
              </div>
            );
          }

          // assistant answer
          const trail: AgentStep[] =
            stepsByMessage[m.id] ??
            ((m.metadata?.agent_steps as AgentStep[] | undefined) ?? EMPTY_STEPS);
          return (
            <AssistantMessage
              key={m.id}
              m={m}
              trail={trail}
              thinkingOpen={!!openThinking[m.id]}
              onToggleThinking={toggleThinking}
              onOpenSources={setSourcesState}
            />
          );
        })}

        {pending && (
          <div className="flex justify-start">
            <div className="max-w-[85%] rounded-2xl rounded-bl-sm border border-zinc-200/80 bg-white px-4 py-3 dark:border-zinc-800 dark:bg-zinc-800">
              <button
                type="button"
                onClick={() => setLiveThinkingOpen((v) => !v)}
                className="flex w-full cursor-pointer items-center gap-2 text-left"
                aria-expanded={liveThinkingOpen}
              >
                {liveSteps.length === 0 ? (
                  <Loader2 className="size-4 animate-spin text-zinc-400" />
                ) : (
                  <span className="relative flex size-2 shrink-0">
                    <span className="absolute inline-flex size-2 animate-ping rounded-full bg-emerald-400 opacity-60" />
                    <span className="relative inline-flex size-2 rounded-full bg-emerald-500" />
                  </span>
                )}
                <span className="min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap text-sm text-zinc-500">
                  {liveSteps.length > 0 ? (
                    <>
                      <span className="align-middle">{liveSteps[liveSteps.length - 1].label}</span>
                      {liveSteps[liveSteps.length - 1].detail && (
                        <span className="ml-1.5 text-zinc-400">
                          · {liveSteps[liveSteps.length - 1].detail}
                        </span>
                      )}
                    </>
                  ) : (
                    "Thinking…"
                  )}
                </span>
                <ChevronDown className={`size-3.5 shrink-0 text-zinc-400 motion-safe:transition-transform motion-safe:duration-200 ${liveThinkingOpen ? "rotate-180" : ""}`} />
              </button>
              {liveThinkingOpen && liveSteps.length > 1 && (
                <div className="animate-in fade-in slide-in-from-top-1 duration-200 ease-out-soft mt-3">
                  <ThinkingTimeline steps={liveSteps.slice(0, -1)} active />
                </div>
              )}
            </div>
          </div>
        )}
        {pending && liveAnswer && (
          <div className="flex justify-start">
            <div className="max-w-[85%] rounded-2xl rounded-bl-sm border border-zinc-200/80 bg-white px-4 py-2.5 text-sm leading-relaxed break-words dark:border-zinc-800 dark:bg-zinc-800">
              <p className="mb-1 text-[10px] text-zinc-400">Draft · validating</p>
              <Markdown>{stripCitationMarkers(liveAnswer)}</Markdown>
            </div>
          </div>
        )}
      </div>

      <div className="sticky bottom-0 mt-2 bg-gradient-to-t from-zinc-50 via-zinc-50 to-transparent pb-0 pt-2 dark:from-zinc-900 dark:via-zinc-900">
        {showJumpToLatest && (
          <div role="status" className="absolute -top-11 left-1/2 z-10 -translate-x-1/2 animate-in fade-in slide-in-from-bottom-2 duration-200">
            <button
              type="button"
              onClick={jumpToLatest}
              className="flex cursor-pointer items-center gap-1.5 rounded-full border border-zinc-200/80 bg-white px-3.5 py-1.5 text-xs font-medium text-zinc-700 shadow-lg motion-safe:transition-colors hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300 dark:hover:bg-zinc-800/50"
            >
              Response ready
              <ArrowDown className="size-3.5" />
            </button>
          </div>
        )}
        <div className="flex items-center gap-2 rounded-2xl border border-zinc-200/80 bg-white p-2 shadow-sm transition-shadow focus-within:border-zinc-400 focus-within:ring-2 focus-within:ring-zinc-950/20 dark:border-zinc-800 dark:bg-zinc-800 dark:focus-within:border-zinc-600 dark:focus-within:ring-zinc-300/20">
          <Input
            ref={inputRef}
            aria-label="Ask about your documents"
            placeholder="Ask about your documents…"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
            disabled={pending}
            maxLength={2000}
            className="border-0 shadow-none focus-visible:ring-0 dark:bg-transparent"
          />
          {pending ? (
            <Button
              size="icon"
              variant="outline"
              onClick={() => streamAbortRef.current?.abort()}
              className="cursor-pointer"
              aria-label="Stop generating"
            >
              <Square className="size-4" />
            </Button>
          ) : (
            <Button
              size="icon"
              onClick={handleSend}
              disabled={!input.trim()}
              className="cursor-pointer disabled:cursor-not-allowed"
              aria-label="Send"
            >
              <Send className="size-4" />
            </Button>
          )}
        </div>
      </div>

      <SourcesDialog state={sourcesState} onOpenChange={(o) => !o && setSourcesState(null)} />
    </main>
  );
}

const EMPTY_STEPS: AgentStep[] = [];

/** One assistant answer. Memoized on the message object so typing in the
 *  composer and streaming tokens do not re-render/re-parse history. */
const AssistantMessage = memo(function AssistantMessage({
  m,
  trail,
  thinkingOpen,
  onToggleThinking,
  onOpenSources,
}: {
  m: ChatMessageDTO;
  trail: AgentStep[];
  thinkingOpen: boolean;
  onToggleThinking: (id: string) => void;
  onOpenSources: (state: SourcesDialogState) => void;
}) {
  const citations = m.citations?.sources ?? [];
  const uniqueCitations = [
    ...new Map(citations.map((c) => [c.document_id, c])).values(),
  ];
  const { error: toastError } = useToastHelpers();
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    },
    []
  );

  const onCopy = async () => {
    try {
      await navigator.clipboard.writeText(stripCitationMarkers(m.content));
      setCopied(true);
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
      copyTimerRef.current = setTimeout(() => setCopied(false), 1500);
    } catch {
      toastError("Copy failed", "Your browser blocked clipboard access.");
    }
  };

  return (
      <div className="space-y-1.5">
        {trail.length > 0 && (
          <div className="pl-1">
            <button
              type="button"
              onClick={() =>
                onToggleThinking(m.id)
              }
              className="flex cursor-pointer items-center gap-1.5 rounded-full border border-zinc-200/70 px-2.5 py-1 text-[11px] text-zinc-500 motion-safe:transition-colors hover:bg-zinc-100 dark:border-zinc-800 dark:hover:bg-zinc-800/70"
              aria-expanded={thinkingOpen}
            >
              <Sparkles className="size-3" />
              Response trail
              <ChevronDown
                className={`size-3 motion-safe:transition-transform motion-safe:duration-200 ${thinkingOpen ? "rotate-180" : ""}`}
              />
            </button>
            {thinkingOpen && (
              <div className="mt-1.5 animate-in fade-in slide-in-from-top-1 duration-200 ease-out-soft">
                <ThinkingTimeline steps={trail} />
              </div>
            )}
          </div>
        )}
        <div className="flex justify-start">
          <div
            className={`max-w-[85%] rounded-2xl rounded-bl-sm border px-4 py-2.5 text-sm leading-relaxed break-words animate-in rise-in-sm duration-300 ease-out-soft ${
              m.status === "failed"
                ? "border-red-200 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300"
                : "border-zinc-200/80 bg-white text-zinc-950 dark:border-zinc-800 dark:text-zinc-50 dark:bg-zinc-800"
            } [content-visibility:auto]`}
          >
            <Markdown>{stripCitationMarkers(m.content)}</Markdown>
            {(() => {
              const mcpTools = (m.metadata?.mcp_tools as string[] | undefined) ?? [];
              return mcpTools.length > 0 ? (
                <div className="mt-2 flex items-center gap-2 rounded-lg border border-emerald-200/70 bg-emerald-50/70 px-3 py-1.5 dark:border-emerald-900/60 dark:bg-emerald-950/40">
                  <Plug className="mt-0.5 size-3 shrink-0 text-emerald-600 dark:text-emerald-400" />
                  <p className="text-[11px] text-emerald-700 dark:text-emerald-300">
                    Generated via MCP: {mcpTools.join(', ')}
                  </p>
                </div>
              ) : null;
            })()}
            {m.needs_info && (
              <div className="mt-2 flex items-start gap-2 rounded-lg border border-sky-200/70 bg-sky-50/70 px-3 py-2 dark:border-sky-900/60 dark:bg-sky-950/40">
                <Sparkles className="mt-0.5 size-3.5 shrink-0 text-sky-500 dark:text-sky-400" />
                <div>
                  <p className="text-[11px] font-medium uppercase tracking-wide text-sky-600 dark:text-sky-400">
                    Need more information
                  </p>
                  <p className="mt-0.5 text-sm text-sky-900 dark:text-sky-200">
                    {m.needs_info}
                  </p>
                </div>
              </div>
            )}
            {m.status === "degraded" && (
              <p className="mt-2 rounded-lg bg-amber-50 px-2 py-1 text-[11px] text-amber-700 dark:bg-amber-950/40 dark:text-amber-400">
                Some sources could not be matched to the answer — showing all sources.
              </p>
            )}
          </div>
        </div>
        {m.latency_ms !== null && (
          <div className="pl-1">
            <span className="text-[10px] text-zinc-400 dark:text-zinc-500 tabular-nums">
              {(m.latency_ms / 1000).toFixed(1)}s
            </span>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-1.5 pl-1">
          <button
            type="button"
            onClick={onCopy}
            aria-label={copied ? "Copied" : "Copy answer"}
            title={copied ? "Copied" : "Copy answer"}
            className="flex cursor-pointer items-center gap-1 rounded-full border border-zinc-200/80 px-2 py-0.5 text-[10px] text-zinc-500 motion-safe:transition-colors hover:bg-zinc-100 dark:border-zinc-800 dark:hover:bg-zinc-800/70"
          >
            {copied ? <Check className="size-3" /> : <Copy className="size-3" />}
            {copied ? "Copied" : "Copy"}
          </button>
          {uniqueCitations.length > 0 && (
            <button
              type="button"
              onClick={() =>
                onOpenSources({ title: "Citations", citations })
              }
              className="flex cursor-pointer items-center gap-1 rounded-full border border-zinc-200/80 px-2 py-0.5 text-[10px] text-zinc-500 motion-safe:transition-colors hover:bg-zinc-100 dark:border-zinc-800 dark:hover:bg-zinc-800/70"
            >
              <FileText className="size-3" />
              Citations ({uniqueCitations.length})
            </button>
          )}
        </div>
      </div>
  );
});

/** Strips [1] / [1, 3] citation markers from stored answers (legacy rows).
 * Newlines and structure are preserved — answers render as markdown. */
function stripCitationMarkers(content: string): string {
  return content.replace(/\[\s*\d{1,2}(?:\s*,\s*\d{1,2})*\s*\]/g, "").replace(/[ \t]{2,}/g, " ");
}

/** Sleek high-level agentic timeline: one line per step, label + short
 * detail. The last step pulses while the turn is still running. */
function ThinkingTimeline({ steps, active = false }: { steps: AgentStep[]; active?: boolean }) {
  return (
    <ol className="relative space-y-1.5 border-l border-zinc-200/70 pl-3 text-xs dark:border-zinc-700/60">
      {steps.map((s, i) => {
        const isLast = i === steps.length - 1;
        return (
          <li key={i} className="relative">
            <span
              className={`absolute -left-[18px] mt-1 block size-1.5 rounded-full ${
                active && isLast
                  ? "bg-emerald-500 animate-pulse"
                  : "bg-zinc-300 dark:bg-zinc-600"
              }`}
            />
            <p className="leading-snug text-zinc-700 dark:text-zinc-300">
              {s.label}
              {s.detail && (
                <span className="ml-1.5 break-all text-zinc-400">
                  · {s.detail}
                </span>
              )}
            </p>
          </li>
        );
      })}
    </ol>
  );
}

function DocumentFilter({
  options,
  selected,
  onToggle,
  onClear,
}: {
  options: DocumentOption[] | null;
  selected: Set<string>;
  onToggle: (id: string) => void;
  onClear: () => void;
}) {
  return (
    <div id="doc-filter-panel" className="mb-3 rounded-2xl border border-zinc-200/80 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-800">
      <div className="mb-2 flex items-center justify-between">
        <p className="text-xs font-medium uppercase tracking-wider text-zinc-400">
          Search scope
        </p>
        {selected.size > 0 && (
          <button
            type="button"
            onClick={onClear}
            className="cursor-pointer text-xs text-zinc-500 underline hover:text-zinc-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-950/30 dark:focus-visible:ring-zinc-300/30"
          >
            Clear ({selected.size} selected)
          </button>
        )}
      </div>
      {options === null ? (
        <Loader2 className="size-4 animate-spin text-zinc-400" />
      ) : options.length === 0 ? (
        <p className="text-sm text-zinc-400">No documents available yet.</p>
      ) : (
        <div className="scrollbar-slim flex max-h-40 flex-wrap gap-1.5 overflow-y-auto pr-1">
          {options.map((d) => {
            const active = selected.has(d.documentId);
            return (
              <button
                key={d.documentId}
                type="button"
                aria-pressed={active}
                onClick={() => onToggle(d.documentId)}
                className={`flex max-w-full cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs motion-safe:transition-colors ${
                  active
                    ? "border-zinc-950 bg-zinc-950 text-zinc-50 dark:border-zinc-100 dark:bg-zinc-100 dark:text-zinc-950"
                    : "border-zinc-200 text-zinc-600 hover:bg-zinc-50 dark:border-zinc-700/50 dark:text-zinc-400 dark:hover:bg-zinc-800/50"
                }`}
              >
                <FileText className="size-3" />
                <span className="max-w-52 truncate">{d.name}</span>
              </button>
            );
          })}
        </div>
      )}
      <p className="mt-2 text-[11px] text-zinc-400">
        {selected.size === 0
          ? "All documents in scope are searched."
          : `Restricted to ${selected.size} selected document${selected.size === 1 ? "" : "s"}.`}
      </p>
    </div>
  );
}
