export const meta = {
  name: 'review-pipeline',
  description: 'Runs the stages of a literature review, from the plan to the published folder. The literature-review skill starts it, not the user.',
  phases: [
    { title: 'Plan', detail: 'the planner divides the topic into domains' },
    { title: 'Research', detail: 'per domain a finder, then an annotator; a describer for the kept web works; the pipeline verifies, merges and builds the bibliographies' },
    { title: 'Evidence', detail: 'the pipeline checks every source; no agents' },
    { title: 'Outline', detail: 'the synthesis planner' },
    { title: 'Write', detail: 'one writer per section' },
    { title: 'Check', detail: 'the pipeline builds and checks the review, the assembler fixes it; delivery and publishing follow inside the pipeline' },
  ],
}

// The script is a thin executor. Every decision about the review is made by
// the command in args.next_command, which answers with one JSON line:
//   agents      start these agents, wait for all of them, then settle the id
//   wait        work is still running; ask again
//   done        the run ended (published or blocked); return the reply
//   superseded  another run owns the review now; return the reply
// The script never builds a path or a command itself: it appends one integer,
// the id of the last action it settled, to next_command.

const REQUIRED_ARGS = ['workdir', 'run', 'next_command', 'agent_prefix', 'skill_name']
// The step runner's Bash timeout in ms, which pipeline.py start computes from
// the same value as the wait of one next call, so the two cannot drift apart.
const TIMEOUT_ARG = 'step_timeout_ms'
const MAX_TURNS = 400
const KNOWN_ACTIONS = ['agents', 'wait', 'done', 'superseded']
const FIRST_PHASE = 'Plan'
// The titles of meta.phases, repeated: the runtime may read meta statically,
// so the body does not reference it (a test pins the two lists equal). They
// are the stages in which something shows: Build, Deliver and Publish run
// inside the pipeline's worker, during a step-runner call, and start no agent.
// They are also an interface: phillit-service builds its live progress view
// from them and from the agents' labels. Tell the service before changing them.
const PHASE_TITLES = ['Plan', 'Research', 'Evidence', 'Outline', 'Write', 'Check']
// Every stage the pipeline can name (its PHASES); a test pins this list too.
const PIPELINE_STAGES = ['Plan', 'Research', 'Evidence', 'Outline', 'Write', 'Build', 'Check',
  'Deliver', 'Publish']
const STEP_LABEL = 'Ask the pipeline for the next step'

const startedBare = !args
  || typeof args !== 'object'
  || REQUIRED_ARGS.some((key) => typeof args[key] !== 'string')
  || args.workdir === ''
  || args.run === ''
  || args.next_command === ''
  || args.skill_name === ''
  || !Number.isInteger(args[TIMEOUT_ARG])
  || args[TIMEOUT_ARG] <= 0

if (startedBare) {
  return {
    status: 'blocked',
    reason: 'Start a review with the ' + ((args && args.skill_name) || 'literature-review') + ' skill.',
  }
}

const stepRunnerSchema = {
  type: 'object',
  properties: { line: { type: 'string' } },
  required: ['line'],
}

const shortText = (error) => String((error && error.message) || error).slice(0, 200)

let lastId = 0
let currentPhase = FIRST_PHASE
let announced = ''
const dispatched = new Set()

// One progress line when the pipeline reports a new stage; never ends the run.
const announce = (stage) => {
  if (typeof stage !== 'string' || stage === announced) {
    return
  }
  announced = stage
  try {
    log('Stage: ' + stage)
  } catch (ignored) {
    // the progress view is optional
  }
}

// One call of the step runner. Throws when the call fails or the reply is not
// a line the pipeline could have printed.
const askNext = async () => {
  const prompt = 'Run this command with the Bash tool in the foreground with timeout '
    + String(args[TIMEOUT_ARG]) + ', '
    + 'and return its stdout line unchanged in "line":\n' + args.next_command + String(lastId)
  const out = await agent(prompt, {
    agentType: args.agent_prefix + 'step-runner',
    label: STEP_LABEL,
    phase: currentPhase,
    schema: stepRunnerSchema,
  })
  if (!out || typeof out.line !== 'string') {
    throw new Error('the step runner returned no line')
  }
  const reply = JSON.parse(out.line)
  if (reply === null || typeof reply !== 'object' || Array.isArray(reply) || typeof reply.action !== 'string') {
    throw new Error('the reply is not an object with an action')
  }
  const action = reply.action.toLowerCase()
  if (!KNOWN_ACTIONS.includes(action)) {
    throw new Error('unknown action: ' + reply.action.slice(0, 40))
  }
  if (action === 'agents') {
    const listed = Array.isArray(reply.agents) && reply.agents.length > 0
      && reply.agents.every((a) => a && typeof a.agent === 'string' && typeof a.prompt === 'string'
        && typeof a.label === 'string')
    if (!Number.isInteger(reply.id) || typeof reply.phase !== 'string' || !listed) {
      throw new Error('an agents reply without an integer id, a phase and a list of agents')
    }
    if (!PIPELINE_STAGES.includes(reply.phase)) {
      throw new Error('an agents reply with an unknown phase: ' + reply.phase.slice(0, 40))
    }
  }
  return { reply, action }
}

// A failed reply is retried once with the same command; a second failure ends
// the run, and the pipeline's own state tells the next start where to resume.
const askWithRetry = async () => {
  let failure = ''
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      return await askNext()
    } catch (error) {
      failure = shortText(error)
      log('step runner reply failed (attempt ' + (attempt + 1) + '): ' + failure)
    }
  }
  return { failure }
}

// Every agent of the fan-out catches its own failure: a failed agent never
// ends the run. The pipeline judges success from the files the agents wrote.
// Nothing here may end the run either, the progress view included.
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']

const startAgents = async (reply) => {
  try {
    phase(reply.phase)
  } catch (error) {
    log('the phase ' + reply.phase + ' could not be shown: ' + shortText(error))
  }
  currentPhase = reply.phase
  try {
    await parallel(reply.agents.map((entry) => async () => {
      try {
        const options = {
          agentType: args.agent_prefix + entry.agent,
          label: entry.label,
          phase: reply.phase,
        }
        if (EFFORTS.includes(entry.effort)) {
          options.effort = entry.effort
        }
        await agent(entry.prompt, options)
      } catch (error) {
        log('agent ' + entry.label + ' failed: ' + shortText(error))
      }
    }))
  } catch (error) {
    log('the fan-out failed: ' + shortText(error))
  }
}

log('review pipeline, run ' + args.run)

for (let turn = 0; turn < MAX_TURNS; turn++) {
  const result = await askWithRetry()
  if (result.failure !== undefined) {
    return { status: 'stopped', reason: 'The step runner failed twice: ' + result.failure }
  }
  const { reply, action } = result
  if (action === 'done' || action === 'superseded') {
    try {
      log('The pipeline finished: ' + String(reply.status || action).slice(0, 40))
    } catch (ignored) {
      // the progress view is optional
    }
    return reply
  }
  announce(reply.phase)
  if (action === 'agents') {
    if (!dispatched.has(reply.id)) {
      dispatched.add(reply.id)
      try {
        await startAgents(reply)
      } catch (error) {
        // the id is settled all the same: Python judges the agents' files
        try {
          log('starting the agents failed: ' + shortText(error))
        } catch (ignored) {
          // nothing more to do
        }
      }
    }
    lastId = reply.id
  } else {
    if (Number.isInteger(reply.id)) {
      lastId = reply.id
    }
    if (typeof reply.phase === 'string') {
      // A wait that names another phase the script shows (the worker ends its
      // call on entering Evidence or Check): show it before the next
      // step-runner call, which then runs under it.
      if (reply.phase !== currentPhase && PHASE_TITLES.includes(reply.phase)) {
        try {
          phase(reply.phase)
        } catch (error) {
          try {
            log('the phase ' + reply.phase + ' could not be shown: ' + shortText(error))
          } catch (ignored) {
            // the progress view is optional
          }
        }
      }
      currentPhase = reply.phase
    }
  }
}

return { status: 'stopped', reason: 'turn limit' }
