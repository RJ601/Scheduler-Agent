export default function RepeatDays({ slot, options, labels = options, onChange, activeDay = slot.day }) {
  const selected = slot.repeat_days || [];
  return <div className="repeat-controls">
    <label className="repeat-toggle">
      <input type="checkbox" checked={!!slot.recurring} onChange={(event) => {
        const recurring = event.target.checked;
        onChange({ recurring, day: activeDay, repeat_days: recurring ? [activeDay] : [] });
      }} />
      Repeat on selected days
    </label>
    {slot.recurring && <fieldset>
      <legend>Days to repeat</legend>
      <div className="repeat-days">{options.map((day, index) => <label key={day}>
        <input type="checkbox" checked={selected.includes(day)} onChange={(event) => {
          const next = event.target.checked ? [...selected, day] : selected.filter((value) => value !== day);
          onChange({ repeat_days: next });
        }} />
        {labels[index]}
      </label>)}</div>
    </fieldset>}
  </div>;
}
