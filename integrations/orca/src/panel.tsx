// Connor panel: which Connors are running, which one has the mic, and how fast each one talks.
// No build step: Orca strips the types and compiles the JSX when the panel loads.
import {
  atom,
  Badge,
  Box,
  Button,
  Callout,
  EmptyState,
  Heading,
  IconButton,
  plugin,
  read,
  RelativeTime,
  Row,
  set,
  Spinner,
  Stack,
  Text,
  type PanelContext,
  type Tone
} from 'orca'
import './protocol'

const SPEEDS = [0.5, 1, 1.5] as const

const snap = atom<ConnorSnapshot | null>(null)
const notice = atom<string | null>(null)

interface Look {
  label: string
  tone: Tone
  live?: boolean
}

export function look(rec: ConnorInstance): Look {
  if (rec.silent) return { label: 'Sin señal', tone: 'danger' }
  switch (rec.state) {
    case 'listening':
      return rec.has_mic ? { label: 'Escuchando', tone: 'success' } : { label: 'En espera', tone: 'neutral' }
    case 'hearing':
      return { label: 'Te está oyendo', tone: 'success', live: true }
    case 'working':
      return { label: 'Trabajando', tone: 'warning', live: true }
    case 'speaking':
      return { label: 'Hablando', tone: 'accent', live: true }
    case 'paused':
      return { label: 'En pausa', tone: 'neutral' }
    case 'asking':
      return { label: 'Te pregunta algo', tone: 'danger' }
    default:
      return { label: rec.state || 'Desconocido', tone: 'neutral' }
  }
}

function fail(error: unknown): void {
  set(notice, `No pude hablar con el worker: ${(error as Error)?.message ?? error}`)
}

async function refresh(): Promise<void> {
  try {
    set(snap, await plugin.request('connor.list'))
  } catch (error) {
    fail(error)
  }
}

async function giveMic(pid: number): Promise<void> {
  try {
    set(snap, await plugin.request('connor.focus', { pid }))
    set(notice, null)
  } catch (error) {
    fail(error)
  }
}

async function changeSpeed(pid: number, speed: number): Promise<void> {
  try {
    set(snap, await plugin.request('connor.speed', { pid, speed }))
  } catch (error) {
    fail(error)
  }
}

async function reveal(pid: number): Promise<void> {
  try {
    const answer = await plugin.request('connor.reveal', { pid })
    set(notice, answer.shown ? null : (answer.message ?? 'No lo encontré en Orca.'))
  } catch (error) {
    fail(error)
  }
}

export function setup(ctx: PanelContext): void {
  ctx.subscriptions.push(plugin.on('connor.changed', (payload) => set(snap, payload)))
  void refresh()
}

function shortSession(session: string | null): string {
  return session ? session.slice(0, 8) : 'nueva'
}

function Instance({ rec }: { rec: ConnorInstance }) {
  const state = look(rec)
  return (
    <Box border={rec.has_mic ? 'success' : true} radius="md" padding="sm" background={rec.has_mic ? 'card' : 'none'}>
      <Stack gap="xs">
        <Row justify="between" align="center">
          <Row gap="xs" align="center">
            {state.live ? <Spinner label={state.label} labelHidden /> : null}
            <Text weight="semibold" truncate>
              {rec.project || rec.cwd}
            </Text>
          </Row>
          <Row gap="xs" align="center">
            <Badge tone={state.tone}>{state.label}</Badge>
            <IconButton
              icon="terminal"
              label="Ir a la terminal"
              tooltip="Ir a la terminal de este Connor"
              size="xs"
              variant="ghost"
              onPress={() => reveal(rec.pid)}
            />
          </Row>
        </Row>
        <Text muted size="xs" truncate>
          {rec.agent} · sesión {shortSession(rec.session)} · abierto hace <RelativeTime at={rec.started * 1000} format="duration" muted />
        </Text>
        {rec.step ? (
          <Text size="sm" truncate>
            {rec.step}
          </Text>
        ) : null}
        <Row justify="between" align="center">
          {rec.has_mic ? (
            <Badge tone="success">Tiene el micrófono</Badge>
          ) : (
            <Button size="sm" variant="outline" icon="play" tooltip="Que este Connor te escuche y hable" onPress={() => giveMic(rec.pid)}>
              Darle el mic
            </Button>
          )}
          <Row gap="none" align="center">
            {SPEEDS.map((speed) => (
              <Button
                key={String(speed)}
                size="xs"
                variant={rec.speed === speed ? 'solid' : 'ghost'}
                tone={rec.speed === speed ? 'accent' : 'neutral'}
                tooltip={`Velocidad de respuesta ${speed}x`}
                onPress={() => changeSpeed(rec.pid, speed)}
              >
                {`${speed}x`}
              </Button>
            ))}
          </Row>
        </Row>
      </Stack>
    </Box>
  )
}

export default function Panel() {
  const current = read(snap)
  const message = read(notice)
  if (current === null) return <Spinner label="Buscando Connors…" />
  const list = current.instances
  const muted = current.activePid === 0 && list.length > 0
  return (
    <Stack gap="md">
      <Row justify="between" align="center">
        <Heading level={2}>Connor</Heading>
        <Badge tone={list.length ? 'accent' : 'neutral'}>
          {list.length === 1 ? '1 activo' : `${list.length} activos`}
        </Badge>
      </Row>
      {message ? (
        <Callout tone="warning" icon="warning">
          {message}
        </Callout>
      ) : null}
      {current.error ? (
        <Callout tone="danger" title="No pude leer el registro">
          {current.error}
        </Callout>
      ) : null}
      {list.length === 0 ? (
        <EmptyState
          icon="agent"
          title="No hay ningún Connor corriendo"
          description="Abrí uno con `connor` en una terminal y va a aparecer acá."
        />
      ) : (
        <Stack gap="sm">
          {muted ? (
            <Callout tone="neutral" icon="pause" title="Micrófono apagado">
              Ningún Connor te escucha ni habla. Elegí uno para seguir.
            </Callout>
          ) : null}
          {list.map((rec) => (
            <Instance key={String(rec.pid)} rec={rec} />
          ))}
          <Row justify="between" align="center">
            <Text muted size="xs">
              Solo el que tiene el micrófono te escucha y habla; los demás aceptan texto.
            </Text>
            {muted ? null : (
              <Button size="sm" variant="ghost" icon="pause" onPress={() => giveMic(0)}>
                Silenciar todos
              </Button>
            )}
          </Row>
        </Stack>
      )}
    </Stack>
  )
}
