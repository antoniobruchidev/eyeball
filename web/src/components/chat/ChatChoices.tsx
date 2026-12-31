import { useId } from 'react'
import { NO_PICK } from '../../lib/chatQuestion'
import type { Choice, Pick } from '../../lib/chatQuestion'
import { visible } from '../../lib/visible'
import { Rest, TextBox } from './ActionInput'
import { Visible } from './Visible'

const OWN = 'Your own words'

/** The agent's questions with their options. */
export function ChatChoices({ choices, picks, onPicks, disabled }: {
  choices: Choice[]
  picks: Pick[]
  /** Without it the options are only shown. */
  onPicks?: (picks: Pick[]) => void
  disabled?: boolean
}) {
  return choices.map((choice, i) => (
    <OneChoice
      key={i} choice={choice} pick={picks[i] ?? NO_PICK} disabled={disabled}
      onPick={onPicks && (pick => onPicks(choices.map((_, at) => (at === i ? pick : picks[at] ?? NO_PICK))))}
    />
  ))
}

function OneChoice({ choice, pick, onPick, disabled }: {
  choice: Choice; pick: Pick; onPick?: (pick: Pick) => void; disabled?: boolean
}) {
  const id = useId()
  const { several, options } = choice
  const type = several ? 'checkbox' : 'radio'
  const choose = (i: number, on: boolean) => {
    if (!several) onPick?.({ ...pick, picked: [i], own: false })
    else onPick?.({ ...pick, picked: on ? [...pick.picked, i] : pick.picked.filter(each => each !== i) })
  }
  // For one answer, own words are instead of an option.
  const own = (change: Partial<Pick>) => onPick?.({ ...pick, picked: several ? pick.picked : [], ...change })

  return (
    <fieldset className="chat-choice">
      <legend><Visible text={choice.question} /></legend>
      {choice.header && <p className="chat-about"><Visible text={choice.header} /></p>}
      {several && <p className="chat-about">You can choose several.</p>}
      <Rest input={choice.more} />
      {options.map((option, i) => (
        <div key={i}>
          <label className="chat-option">
            {onPick && (
              <input
                type={type} name={id} disabled={disabled} checked={pick.picked.includes(i)}
                aria-label={visible(option.label)} aria-describedby={`${id}-${i}`}
                onChange={event => choose(i, event.target.checked)}
              />
            )}
            <span>
              <span className="chat-option-label"><Visible text={option.label} /></span>
              <span id={`${id}-${i}`} className="chat-option-about"><Visible text={option.description} /></span>
            </span>
          </label>
          {option.preview && <TextBox text={option.preview} />}
          <Rest input={option.more} />
        </div>
      ))}
      {onPick && (
        <div className="chat-option">
          {options.length > 0 && (
            <input
              type={type} name={id} disabled={disabled} checked={pick.own} aria-label={OWN}
              onChange={event => own({ own: event.target.checked })}
            />
          )}
          <textarea
            rows={1} aria-label={OWN} placeholder={OWN} disabled={disabled} value={pick.text}
            onChange={event => own({ text: event.target.value, own: event.target.value.trim() !== '' })}
          />
        </div>
      )}
    </fieldset>
  )
}
