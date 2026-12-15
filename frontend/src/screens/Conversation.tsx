import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api, call, newIdempotencyKey } from "../api/client";
import { Button, EmptyState, ErrorView, Loading, Monogram, Notice, Row, Screen, Section } from "../components/ui";
import { errorMessage, useI18n } from "../i18n";
import { formatDateTime } from "../shared/format";
import { useNavigation } from "../shared/navigation";
import { useSession } from "../shared/session";

interface ChatMessage {
  id: string;
  direction: string;
  text: string;
  created_at: string;
  author_name?: string;
  delivery_status?: string;
}

/** Messages as bubbles: `mine` decides which side is ours (the team, or the client). */
function Thread({ messages, mine }: { messages: ChatMessage[]; mine: string }) {
  const { language, t } = useI18n();
  const { timeZone } = useSession();
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [messages.length]);
  return (
    <div className="chat">
      {messages.map((message) => {
        const ours = message.direction === mine;
        return (
          <div key={message.id} className={`chat-bubble${ours ? " chat-bubble-mine" : ""}`}>
            <span className="chat-text">{message.text}</span>
            <span className="chat-meta">
              {message.author_name ? `${message.author_name} · ` : ""}
              {formatDateTime(message.created_at, timeZone, language)}
              {message.delivery_status === "failed" ? ` · ${t("chat.failed")}` : ""}
            </span>
          </div>
        );
      })}
      <div ref={end} />
    </div>
  );
}

function Composer({ busy, disabled, onSend }: { busy: boolean; disabled?: boolean; onSend: (text: string) => Promise<unknown> }) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  return (
    <div className="chat-composer">
      <textarea
        className="input"
        rows={2}
        maxLength={3500}
        value={text}
        disabled={disabled}
        placeholder={t("chat.placeholder")}
        onChange={(event) => setText(event.target.value)}
      />
      <Button
        busy={busy}
        disabled={disabled || !text.trim()}
        onClick={() => {
          void onSend(text.trim()).then(() => setText(""), () => undefined);
        }}
      >
        {t("chat.send")}
      </Button>
    </div>
  );
}

/** Staff: clients who wrote or were written to, latest first (only those the role may answer). */
export function Conversations() {
  const { language, t } = useI18n();
  const { timeZone } = useSession();
  const { push } = useNavigation();
  const pages = useInfiniteQuery({
    queryKey: ["master", "conversations"],
    initialPageParam: 1,
    queryFn: ({ pageParam }) => call(api.GET("/api/app/v1/master/conversations", { params: { query: { page: pageParam } } })),
    getNextPageParam: (last) => (last.has_next ? last.page + 1 : undefined),
  });
  const items = pages.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <Screen title={t("chat.inbox")}>
      {pages.isPending ? (
        <Loading />
      ) : pages.isError ? (
        <ErrorView error={pages.error} onRetry={() => pages.refetch()} />
      ) : items.length ? (
        <Section>
          {items.map((item) => (
            <Row
              key={item.client_id}
              leading={<Monogram name={item.client_name} />}
              title={item.client_name}
              subtitle={`${item.last_direction === "master_to_client" ? `${t("chat.you")}: ` : ""}${item.last_text}`}
              detail={<span className="muted small">{formatDateTime(item.last_at, timeZone, language)}</span>}
              chevron
              onClick={() => push({ name: "conversation", clientId: item.client_id })}
            />
          ))}
        </Section>
      ) : (
        <EmptyState icon="inbox" text={t("chat.empty")} />
      )}
      {pages.hasNextPage ? (
        <Button variant="secondary" busy={pages.isFetchingNextPage} onClick={() => pages.fetchNextPage()}>
          {t("salon.more")}
        </Button>
      ) : null}
    </Screen>
  );
}

/** Staff: one client's conversation; a reply goes to the client through the bot. */
export function Conversation({ clientId }: { clientId: string }) {
  const { language, t } = useI18n();
  const { platform } = useSession();
  const queryClient = useQueryClient();
  const key = useRef(newIdempotencyKey());
  const thread = useQuery({
    queryKey: ["master", "conversation", clientId],
    queryFn: () =>
      call(api.GET("/api/app/v1/master/conversations/{client_id}", { params: { path: { client_id: clientId } } })),
    refetchInterval: 20_000,
  });
  const send = useMutation({
    mutationFn: (text: string) =>
      call(
        api.POST("/api/app/v1/master/conversations/{client_id}", {
          params: { path: { client_id: clientId }, header: { "Idempotency-Key": key.current } },
          body: { text },
        }),
      ),
    onSuccess: (data) => {
      platform.haptic("success");
      key.current = newIdempotencyKey();
      queryClient.setQueryData(["master", "conversation", clientId], data);
      void queryClient.invalidateQueries({ queryKey: ["master", "conversations"] });
    },
    onError: () => platform.haptic("error"),
  });
  if (thread.isPending) return <Screen title={t("chat.title")}><Loading /></Screen>;
  if (thread.isError) return <Screen><ErrorView error={thread.error} onRetry={() => thread.refetch()} /></Screen>;
  const data = thread.data;
  return (
    <Screen title={data.client_name}>
      {data.messages.length ? <Thread messages={data.messages} mine="master_to_client" /> : <EmptyState icon="inbox" text={t("chat.noMessages")} />}
      {!data.can_reply ? <Notice>{t("chat.cannotReach")}</Notice> : null}
      {send.isError ? <Notice kind="error">{errorMessage(language, send.error)}</Notice> : null}
      <Composer busy={send.isPending} disabled={!data.can_reply} onSend={(text) => send.mutateAsync(text)} />
    </Screen>
  );
}

/** Client: write to the salon; the owner and the masters who may answer get it in Telegram. */
export function ClientMessages() {
  const { language, t } = useI18n();
  const { me, platform } = useSession();
  const queryClient = useQueryClient();
  const key = useRef(newIdempotencyKey());
  const thread = useQuery({
    queryKey: ["client", "messages"],
    queryFn: () => call(api.GET("/api/app/v1/client/messages")),
    refetchInterval: 20_000,
  });
  const send = useMutation({
    mutationFn: (text: string) =>
      call(api.POST("/api/app/v1/client/messages", { params: { header: { "Idempotency-Key": key.current } }, body: { text } })),
    onSuccess: (data) => {
      platform.haptic("success");
      key.current = newIdempotencyKey();
      queryClient.setQueryData(["client", "messages"], data);
    },
    onError: () => platform.haptic("error"),
  });
  return (
    <Screen title={t("chat.writeTo", { name: me.partner.name })}>
      {thread.isPending ? (
        <Loading />
      ) : thread.isError ? (
        <ErrorView error={thread.error} onRetry={() => thread.refetch()} />
      ) : thread.data.messages.length ? (
        <Thread messages={thread.data.messages} mine="client_to_master" />
      ) : (
        <EmptyState icon="inbox" text={t("chat.clientHint")} />
      )}
      {send.isError ? <Notice kind="error">{errorMessage(language, send.error)}</Notice> : null}
      <Composer busy={send.isPending} onSend={(text) => send.mutateAsync(text)} />
    </Screen>
  );
}
