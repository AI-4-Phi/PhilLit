// Runs a Claude Code workflow script against stubs and prints a JSON transcript.
//
// Usage: node run_workflow_stub.mjs <workflow.js>   (scenario as JSON on stdin)
//
// Scenario keys:
//   hasArgs   false: run with args undefined (the bare slash command). Default true.
//   args      the args object (ignored when hasArgs is false)
//   replies   what the fake step-runner answers, one entry per call, in order:
//               a string                  its "line" (any text, valid or not)
//               an object with "throw"    the agent call throws that message
//               an object with "noLine"   the agent returns {} (no line)
//               any other object          JSON-serialised into "line"
//   whenExhausted   "wait" (default): answer {"action":"wait","id":1} for every
//             further call; "error": throw
//   throwingLabels  labels of fan-out agents that throw
//   throwingPhase   true: phase() throws
//   throwingParallel  true: parallel() throws before it starts anything
//   throwingLogMatching  log() throws for a message that contains this text
//
// The fake step-runner is stateful: it parses the "--settled N" value that ends
// each prompt and records it, so a test can assert what the script settled.
// Transcript: {result, settled, calls: [{prompt, opts}], phases, logs}.
import { readFileSync } from 'node:fs'

const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor

const workflowPath = process.argv[2]
const scenario = JSON.parse(readFileSync(0, 'utf8') || '{}')

let source = readFileSync(workflowPath, 'utf8')
if (!source.startsWith('export const meta')) {
  throw new Error('the workflow must begin with `export const meta`')
}
source = source.replace('export const meta', 'const meta')

const transcript = { result: null, settled: [], calls: [], phases: [], logs: [] }
const replies = [...(scenario.replies || [])]
const whenExhausted = scenario.whenExhausted || 'wait'
const throwingLabels = new Set(scenario.throwingLabels || [])
const throwingLogMatching = scenario.throwingLogMatching

const agent = async (prompt, opts = {}) => {
  transcript.calls.push({ prompt, opts })
  if (String(opts.agentType || '').endsWith('step-runner')) {
    const settled = /(?:--settled )(\S*)$/.exec(prompt)
    transcript.settled.push(settled ? settled[1] : null)
    let entry
    if (replies.length > 0) {
      entry = replies.shift()
    } else if (whenExhausted === 'wait') {
      entry = { action: 'wait', id: 1 }
    } else {
      throw new Error('the scenario ran out of replies')
    }
    if (typeof entry === 'string') return { line: entry }
    if (entry && entry.throw !== undefined) throw new Error(entry.throw)
    if (entry && entry.noLine) return {}
    return { line: JSON.stringify(entry) }
  }
  if (throwingLabels.has(opts.label)) throw new Error('agent failed: ' + opts.label)
  return {}
}
const parallel = async (thunks) => {
  if (scenario.throwingParallel) throw new Error('parallel failed')
  return Promise.all(thunks.map(async (thunk) => {
    try {
      return await thunk()
    } catch {
      return null
    }
  }))
}
const phase = (title) => {
  transcript.phases.push(title)
  if (scenario.throwingPhase) throw new Error('phase failed')
}
const log = (message) => {
  transcript.logs.push(String(message))
  if (throwingLogMatching && String(message).includes(throwingLogMatching)) {
    throw new Error('log failed')
  }
}

const args = scenario.hasArgs === false ? undefined : scenario.args

// Names a workflow script must not reach: shadowed so that a use fails the test.
const noMath = Object.fromEntries(
  Object.getOwnPropertyNames(Math).filter((k) => k !== 'random').map((k) => [k, Math[k]]))
const body = new AsyncFunction(
  'agent', 'parallel', 'phase', 'log', 'args', 'Date', 'Math', 'require', 'process',
  source,
)
transcript.result = await body(agent, parallel, phase, log, args, undefined, noMath, undefined, undefined)
process.stdout.write(JSON.stringify(transcript))
