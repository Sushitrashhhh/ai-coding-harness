import { useEffect, useMemo, useRef, useState } from "react";
import {
  Badge, Button, Card, Collapse, Grid, Group, Loader, Paper, ScrollArea, Stack, Text, ThemeIcon,
  Timeline, UnstyledButton,
} from "@mantine/core";
import {
  IconAlertTriangle, IconBolt, IconBrain, IconChevronDown, IconChevronRight, IconDownload,
  IconFileDiff, IconFlag, IconMessage, IconShieldCheck, IconTerminal2, IconTool,
} from "@tabler/icons-react";
import { Diff, Hunk, parseDiff } from "react-diff-view";
import { STATUS_COLOR, TERMINAL } from "./status.js";

function useRunEvents(id) {
  const [events, setEvents] = useState([]);
  useEffect(() => {
    setEvents([]);
    const es = new EventSource(`/api/runs/${id}/events`);
    es.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      // dedupe by seq in case the browser reconnects and the server replays
      setEvents((prev) => (prev.length && prev[prev.length - 1].seq >= ev.seq ? prev : [...prev, ev]));
      if (ev.type === "end") es.close();
    };
    return () => es.close();
  }, [id]);
  return events;
}

function useStickToBottom(dep) {
  const ref = useRef(null);
  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTo({ top: el.scrollHeight });
  }, [dep]);
  return ref;
}

function Expandable({ title, children, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <>
      <UnstyledButton onClick={() => setOpen((o) => !o)}>
        <Group gap={4} wrap="nowrap">
          {open ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
          {title}
        </Group>
      </UnstyledButton>
      <Collapse in={open}>
        <Paper mt={4} p="xs" bg="dark.8" radius="sm">{children}</Paper>
      </Collapse>
    </>
  );
}

const argLabel = (a) => a.path || a.command || "";

/** Turn the raw event stream into timeline entries (a tool call + its result = one entry). */
function toTimeline(events) {
  const items = [];
  for (const ev of events) {
    if (ev.type === "tool_result" && items.length && items[items.length - 1].type === "tool_call") {
      items[items.length - 1].result = ev.data.result;
    } else if (!["terminal", "diff"].includes(ev.type)) {
      items.push({ ...ev, ...(ev.type === "tool_call" ? { data: ev.data } : {}) });
    }
  }
  return items;
}

function TraceEntry({ item }) {
  const d = item.data;
  switch (item.type) {
    case "status":
      return { color: STATUS_COLOR[d.status], icon: <IconFlag size={12} />,
        body: <Text size="sm" fw={600} c={`${STATUS_COLOR[d.status]}.4`}>{d.status}</Text> };
    case "sandbox_ready":
      return { color: "yellow", icon: <IconBolt size={12} />,
        body: <Text size="sm">Sandbox <code>{d.container}</code> ready in <b>{d.startup_ms} ms</b></Text> };
    case "reasoning":
      return { color: "violet", icon: <IconBrain size={12} />,
        body: <Expandable title={<Text size="sm" c="violet.3">Reasoning</Text>}>
          <Text className="mono" c="dimmed">{d.text}</Text></Expandable> };
    case "thought":
      return { color: "cyan", icon: <IconMessage size={12} />, body: <Text size="sm">{d.text}</Text> };
    case "tool_call": {
      const err = item.result?.error;
      return { color: err ? "red" : "blue", icon: <IconTool size={12} />,
        body: <Expandable title={
          <Text size="sm" ff="monospace">
            <Text span c="blue.3" ff="monospace" fw={600}>{d.name}</Text>({argLabel(d.args)})
            {err && <Text span c="red.4" size="xs"> error</Text>}
          </Text>}>
          <Text size="xs" c="dimmed" mb={2}>arguments</Text>
          <pre className="mono">{JSON.stringify(d.args, null, 2)}</pre>
          {item.result && <>
            <Text size="xs" c="dimmed" mt="xs" mb={2}>result</Text>
            <pre className="mono">{JSON.stringify(item.result, null, 2)}</pre>
          </>}
        </Expandable> };
    }
    case "error":
      return { color: "red", icon: <IconAlertTriangle size={12} />, body: <Text size="sm" c="red.4">{d.message}</Text> };
    case "end":
      return { color: STATUS_COLOR[d.status], icon: <IconShieldCheck size={12} />,
        body: <Text size="sm"><b>Finished: {d.status}</b>{d.summary ? ` — ${d.summary}` : ""}</Text> };
    default:
      return null;
  }
}

function TracePanel({ events }) {
  const items = useMemo(() => toTimeline(events), [events]);
  const ref = useStickToBottom(items.length);
  return (
    <Card withBorder radius="md" h="100%">
      <Group mb="sm" gap="xs"><IconBrain size={18} /><Text fw={700}>Execution trace</Text></Group>
      <ScrollArea h={460} viewportRef={ref}>
        {items.length === 0 ? <Group gap="xs"><Loader size="xs" /><Text size="sm" c="dimmed">Waiting for agent…</Text></Group> : (
          <Timeline bulletSize={22} lineWidth={2}>
            {items.map((it) => {
              const e = TraceEntry({ item: it });
              return e && (
                <Timeline.Item key={it.seq} bullet={<ThemeIcon size={22} radius="xl" color={e.color}>{e.icon}</ThemeIcon>}>
                  {e.body}
                </Timeline.Item>
              );
            })}
          </Timeline>
        )}
      </ScrollArea>
    </Card>
  );
}

function TerminalPanel({ events }) {
  const term = events.filter((e) => e.type === "terminal");
  const ref = useStickToBottom(term.length);
  return (
    <Card withBorder radius="md" h="100%">
      <Group mb="sm" gap="xs"><IconTerminal2 size={18} /><Text fw={700}>Terminal</Text></Group>
      <ScrollArea h={460} viewportRef={ref} className="term" style={{ borderRadius: 8 }}>
        <Stack gap="md" p="sm">
          {term.length === 0 && <Text size="sm" c="dimmed">No commands run yet.</Text>}
          {term.map((ev) => (
            <div key={ev.seq}>
              <Group gap="xs">
                {ev.data.final && <Badge size="xs" color="grape">harness verify</Badge>}
                <Text className="mono cmd">$ {ev.data.command}</Text>
              </Group>
              <pre className="mono">{ev.data.output}</pre>
              <Badge size="xs" variant="light" color={ev.data.exit_code === 0 ? "teal" : "red"}>
                exit {ev.data.exit_code}
              </Badge>
            </div>
          ))}
        </Stack>
      </ScrollArea>
    </Card>
  );
}

function DiffPanel({ text, id }) {
  const files = useMemo(() => {
    try { return text ? parseDiff(text) : []; } catch { return []; }
  }, [text]);
  const add = files.reduce((n, f) => n + f.hunks.reduce((m, h) => m + h.changes.filter((c) => c.type === "insert").length, 0), 0);
  const del = files.reduce((n, f) => n + f.hunks.reduce((m, h) => m + h.changes.filter((c) => c.type === "delete").length, 0), 0);
  return (
    <Card withBorder radius="md">
      <Group justify="space-between" mb="sm">
        <Group gap="xs">
          <IconFileDiff size={18} /><Text fw={700}>Generated changes</Text>
          {files.length > 0 && <>
            <Badge variant="light" color="gray">{files.length} file{files.length > 1 ? "s" : ""}</Badge>
            <Text size="sm" c="teal.4" fw={600}>+{add}</Text><Text size="sm" c="red.4" fw={600}>−{del}</Text>
          </>}
        </Group>
        {text && <Button size="xs" variant="light" component="a" href={`/api/runs/${id}/patch`} target="_blank"
          leftSection={<IconDownload size={14} />}>Download .patch</Button>}
      </Group>
      {files.length === 0 ? (
        <Text size="sm" c="dimmed">{text === undefined ? "The diff appears when the agent finishes." : "No changes."}</Text>
      ) : (
        <Stack gap="md" className="diff-wrap">
          {files.map((f) => (
            <Paper key={`${f.oldPath}-${f.newPath}`} withBorder radius="sm" style={{ overflow: "hidden" }}>
              <Group px="sm" py={6} bg="dark.6" justify="space-between">
                <Text ff="monospace" size="sm" fw={600}>{f.newPath === "/dev/null" ? f.oldPath : f.newPath}</Text>
                <Badge size="xs" variant="outline" color={{ add: "teal", delete: "red" }[f.type] ?? "blue"}>{f.type}</Badge>
              </Group>
              <Diff viewType="split" diffType={f.type} hunks={f.hunks}>
                {(hunks) => hunks.map((h) => <Hunk key={h.content} hunk={h} />)}
              </Diff>
            </Paper>
          ))}
        </Stack>
      )}
    </Card>
  );
}

export default function RunView({ id }) {
  const events = useRunEvents(id);
  const status = [...events].reverse().find((e) => e.type === "status")?.data.status ?? "queued";
  const end = events.find((e) => e.type === "end");
  const diff = [...events].reverse().find((e) => e.type === "diff")?.data.diff;
  const m = end?.data.metrics;

  return (
    <Stack>
      <Card withBorder radius="md" py="sm">
        <Group justify="space-between">
          <Group gap="sm">
            <Text fw={700} ff="monospace">run {id}</Text>
            <Badge color={STATUS_COLOR[status]} variant={TERMINAL.includes(status) ? "filled" : "light"}
              leftSection={TERMINAL.includes(status) ? null : <Loader size={10} color={STATUS_COLOR[status]} />}>
              {status}
            </Badge>
          </Group>
          {m && (
            <Group gap="lg">
              <Metric label="startup" value={m.startup_ms != null ? `${m.startup_ms} ms` : "–"} />
              <Metric label="total" value={`${(m.total_ms / 1000).toFixed(1)} s`} />
              <Metric label="steps" value={m.steps ?? 0} />
              <Metric label="files" value={m.files_changed ?? 0} />
              <Metric label="tests" value={m.tests_passed ? "passed" : "failed"} color={m.tests_passed ? "teal.4" : "red.4"} />
            </Group>
          )}
        </Group>
      </Card>
      <Grid>
        <Grid.Col span={{ base: 12, lg: 6 }}><TracePanel events={events} /></Grid.Col>
        <Grid.Col span={{ base: 12, lg: 6 }}><TerminalPanel events={events} /></Grid.Col>
      </Grid>
      <DiffPanel text={diff} id={id} />
    </Stack>
  );
}

function Metric({ label, value, color }) {
  return (
    <div>
      <Text size="xs" c="dimmed" tt="uppercase" fw={700}>{label}</Text>
      <Text size="sm" fw={600} c={color}>{value}</Text>
    </div>
  );
}
