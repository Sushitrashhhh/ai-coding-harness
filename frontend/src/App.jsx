import { useEffect, useMemo, useState } from "react";
import {
  AppShell, Badge, Box, Button, Card, Divider, Group, NumberInput, Paper, RingProgress,
  ScrollArea, Select, SimpleGrid, Stack, Text, TextInput, Textarea, ThemeIcon, Title, Tooltip,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconActivity, IconBolt, IconCircleCheck, IconCircleX, IconClock, IconCpu,
  IconPlayerPlay, IconRobot, IconRocket, IconStack2,
} from "@tabler/icons-react";
import RunView from "./RunView.jsx";
import { ACTIVE, STATUS_COLOR } from "./status.js";

const CUSTOM = "__custom";

function StatCard({ label, value, icon: Icon, color, hint }) {
  return (
    <Paper withBorder p="md" radius="md">
      <Group justify="space-between" wrap="nowrap">
        <div>
          <Text size="xs" c="dimmed" tt="uppercase" fw={700}>{label}</Text>
          <Text fw={700} fz={26} lh={1.2}>{value ?? "–"}</Text>
          {hint && <Text size="xs" c="dimmed">{hint}</Text>}
        </div>
        <ThemeIcon variant="light" color={color} size={42} radius="md"><Icon size={24} /></ThemeIcon>
      </Group>
    </Paper>
  );
}

function SuccessRing({ stats }) {
  const done = (stats?.succeeded ?? 0) + (stats?.failed ?? 0);
  const rate = done ? Math.round(((stats.succeeded ?? 0) / done) * 100) : 0;
  return (
    <Paper withBorder p="md" radius="md">
      <Group wrap="nowrap" gap="sm">
        <RingProgress size={70} thickness={7} roundCaps
          sections={done ? [{ value: rate, color: "teal" }, { value: 100 - rate, color: "red" }] : [{ value: 100, color: "dark.4" }]}
          label={<Text ta="center" fw={700} size="sm">{done ? `${rate}%` : "–"}</Text>} />
        <div>
          <Text size="xs" c="dimmed" tt="uppercase" fw={700}>Success rate</Text>
          <Text size="sm">{stats?.succeeded ?? 0} passed · {stats?.failed ?? 0} failed</Text>
        </div>
      </Group>
    </Paper>
  );
}

function LaunchForm({ examples, onLaunched }) {
  const [preset, setPreset] = useState(null);
  const [form, setForm] = useState({ repo: "", task: "", test_cmd: "", count: 1 });
  const [busy, setBusy] = useState(false);

  // pick the first example once they load
  useEffect(() => {
    if (!preset && examples.length) choose(examples[0].name);
  }, [examples]); // eslint-disable-line react-hooks/exhaustive-deps

  function choose(name) {
    setPreset(name);
    const ex = examples.find((e) => e.name === name);
    if (ex) setForm((f) => ({ ...f, repo: ex.repo, task: ex.task, test_cmd: ex.test_cmd }));
  }

  async function post(body) {
    const res = await fetch("/api/runs", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
    return (await res.json()).ids;
  }

  async function launch(all) {
    setBusy(true);
    try {
      const jobs = all
        ? examples.map((e) => ({ repo: e.repo, task: e.task, test_cmd: e.test_cmd, count: Number(form.count) }))
        : [{ ...form, count: Number(form.count) }];
      const ids = (await Promise.all(jobs.map(post))).flat();
      notifications.show({ color: "violet", icon: <IconRocket size={18} />, title: "Agents launched",
        message: `${ids.length} run${ids.length > 1 ? "s" : ""} queued` });
      onLaunched(ids[0]);
    } catch (e) {
      notifications.show({ color: "red", title: "Launch failed", message: String(e.message || e) });
    } finally {
      setBusy(false);
    }
  }

  const ex = examples.find((e) => e.name === preset);
  const set = (k) => (e) => setForm({ ...form, [k]: e?.target ? e.target.value : e });

  return (
    <Card withBorder radius="md" p="md">
      <Stack gap="sm">
        <Group justify="space-between">
          <Text fw={700}>Launch agents</Text>
          {ex?.kind && <Badge variant="light" size="sm">{ex.kind}</Badge>}
        </Group>
        <Select label="Example repo" placeholder="Pick a test repo" allowDeselect={false}
          data={[...examples.map((e) => ({ value: e.name, label: e.title })), { value: CUSTOM, label: "Custom repo…" }]}
          value={preset} onChange={(v) => (v === CUSTOM ? setPreset(CUSTOM) : choose(v))} />
        <TextInput label="Repository" description="git URL or local path" value={form.repo} onChange={set("repo")} />
        <Textarea label="Task" autosize minRows={3} maxRows={6} value={form.task} onChange={set("task")} />
        <TextInput label="Test command" value={form.test_cmd} onChange={set("test_cmd")}
          styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)" } }} />
        <NumberInput label="Parallel agents" min={1} max={500} value={form.count} onChange={set("count")} />
        <Button leftSection={<IconPlayerPlay size={16} />} loading={busy} disabled={!form.repo || !form.task}
          onClick={() => launch(false)}>
          Launch {form.count > 1 ? `${form.count} agents` : "agent"}
        </Button>
        <Button variant="light" leftSection={<IconStack2 size={16} />} loading={busy}
          disabled={!examples.length} onClick={() => launch(true)}>
          Run all {examples.length} examples
        </Button>
      </Stack>
    </Card>
  );
}

function RunGrid({ runs, selected, onSelect }) {
  const name = (repo) => repo.replace(/[\\/]+$/, "").split(/[\\/]/).pop();
  return (
    <Card withBorder radius="md" p="md">
      <Group justify="space-between" mb="xs">
        <Text fw={700}>Runs</Text>
        <Text size="xs" c="dimmed">{runs.length} total</Text>
      </Group>
      {runs.length === 0 ? (
        <Text size="sm" c="dimmed">No runs yet.</Text>
      ) : (
        <Group gap={5}>
          {runs.map((r) => (
            <Tooltip key={r.id} withArrow
              label={`${r.id} · ${name(r.repo)} · ${r.status}${r.metrics?.total_ms ? ` · ${(r.metrics.total_ms / 1000).toFixed(1)}s` : ""}`}>
              <Box className={`run-cell ${selected === r.id ? "selected" : ""} ${ACTIVE.includes(r.status) ? "pulse" : ""}`}
                bg={`${STATUS_COLOR[r.status] ?? "gray"}.6`} onClick={() => onSelect(r.id)} />
            </Tooltip>
          ))}
        </Group>
      )}
      <Divider my="sm" />
      <Group gap="xs">
        {["queued", "running", "succeeded", "failed"].map((s) => (
          <Badge key={s} size="xs" variant="dot" color={STATUS_COLOR[s]}>{s}</Badge>
        ))}
      </Group>
    </Card>
  );
}

export default function App() {
  const [runs, setRuns] = useState([]);
  const [stats, setStats] = useState(null);
  const [examples, setExamples] = useState([]);
  const [selected, setSelected] = useState(null);
  const [online, setOnline] = useState(true);

  useEffect(() => {
    fetch("/api/examples").then((r) => r.json()).then(setExamples).catch(() => {});
    let alive = true;
    const tick = async () => {
      try {
        const [r, s] = await Promise.all([
          fetch("/api/runs").then((x) => x.json()),
          fetch("/api/stats").then((x) => x.json()),
        ]);
        if (alive) { setRuns(r); setStats(s); setOnline(true); }
      } catch {
        if (alive) setOnline(false);
      }
    };
    tick();
    const id = setInterval(tick, 1500);
    return () => { alive = false; clearInterval(id); };
  }, []);

  const ordered = useMemo(() => [...runs].sort((a, b) => a.created - b.created), [runs]);

  return (
    <AppShell header={{ height: 60 }} navbar={{ width: 380, breakpoint: "sm" }} padding="md">
      <AppShell.Header px="md">
        <Group h="100%" justify="space-between">
          <Group gap="sm">
            <ThemeIcon size={34} radius="md" variant="gradient" gradient={{ from: "violet", to: "cyan" }}>
              <IconRobot size={20} />
            </ThemeIcon>
            <Title order={4}>Agent Harness</Title>
            <Badge variant="light" color={stats?.mock_llm ? "yellow" : "violet"}>
              {stats ? (stats.mock_llm ? "mock LLM" : stats.model) : "…"}
            </Badge>
            {stats?.sandbox_backend && (
              <Badge variant="light" color={stats.sandbox_backend === "e2b" ? "orange" : "blue"}>
                {stats.sandbox_backend === "e2b" ? "E2B cloud sandboxes" : "local Docker sandboxes"}
              </Badge>
            )}
          </Group>
          <Badge variant="dot" color={online ? "teal" : "red"}>
            {online ? "backend connected" : "backend offline (:8000)"}
          </Badge>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p="md">
        <ScrollArea type="never">
          <Stack>
            <LaunchForm examples={examples} onLaunched={setSelected} />
            <RunGrid runs={ordered} selected={selected} onSelect={setSelected} />
          </Stack>
        </ScrollArea>
      </AppShell.Navbar>

      <AppShell.Main>
        <Stack>
          <SimpleGrid cols={{ base: 2, md: 3, xl: 6 }}>
            <StatCard label="Active" value={stats?.active} icon={IconActivity} color="blue"
              hint={`${stats?.queued ?? 0} queued`} />
            <StatCard label="Succeeded" value={stats?.succeeded} icon={IconCircleCheck} color="teal" />
            <StatCard label="Failed" value={stats?.failed} icon={IconCircleX} color="red" />
            <StatCard label="Peak concurrent" value={stats?.peak_active} icon={IconCpu} color="grape" />
            <StatCard label="Startup p50 / p95" icon={IconBolt} color="yellow"
              value={stats?.startup_p50_ms != null ? `${(stats.startup_p50_ms / 1000).toFixed(2)}s` : null}
              hint={stats?.startup_p95_ms != null ? `p95 ${(stats.startup_p95_ms / 1000).toFixed(2)}s` : null} />
            <SuccessRing stats={stats} />
          </SimpleGrid>

          {selected ? (
            <RunView id={selected} />
          ) : (
            <Card withBorder radius="md" p="xl">
              <Stack align="center" gap="xs">
                <ThemeIcon size={48} radius="xl" variant="light"><IconClock size={26} /></ThemeIcon>
                <Text fw={600}>No run selected</Text>
                <Text size="sm" c="dimmed">Launch agents on the left, or click a square in the run grid.</Text>
              </Stack>
            </Card>
          )}
        </Stack>
      </AppShell.Main>
    </AppShell>
  );
}
