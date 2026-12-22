export type StudyCalendar = { start_date: string; daily_minutes: number; weekdays: number[] }
const weekdays = ["월", "화", "수", "목", "금", "토", "일"]

export function CalendarFields({
  value,
  onChange,
}: {
  value: StudyCalendar
  onChange: (next: StudyCalendar) => void
}) {
  return (
    <div className="course-calendar">
      <div className="dates">
        <label>
          계획 기준일
          <input
            type="date"
            required
            value={value.start_date}
            onChange={(e) => onChange({ ...value, start_date: e.target.value })}
          />
        </label>
        <label>
          학습일마다 확보할 최소 시간(분)
          <input
            type="number"
            min={1}
            max={1440}
            required
            placeholder="예: 15"
            value={value.daily_minutes || ""}
            onChange={(e) => onChange({ ...value, daily_minutes: Number(e.target.value) })}
          />
        </label>
      </div>
      <fieldset>
        <legend>학습 가능한 요일</legend>
        <div className="study-buttons">
          {weekdays.map((day, i) => (
            <label key={day}>
              <input
                type="checkbox"
                checked={value.weekdays.includes(i)}
                onChange={(e) =>
                  onChange({
                    ...value,
                    weekdays: e.target.checked
                      ? [...value.weekdays, i].sort()
                      : value.weekdays.filter((d) => d !== i),
                  })
                }
              />
              {day}
            </label>
          ))}
        </div>
      </fieldset>
    </div>
  )
}
