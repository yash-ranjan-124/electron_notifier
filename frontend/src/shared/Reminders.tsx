const DAY = 24 * 60;
const PRESETS = [14 * DAY, 7 * DAY, 3 * DAY, DAY, 60];

function describe(minutes: number): string {
  const [amount, unit] =
    minutes % DAY === 0 ? [minutes / DAY, "day"] : minutes % 60 === 0 ? [minutes / 60, "hour"] : [minutes, "minute"];
  return `${amount} ${unit}${amount === 1 ? "" : "s"} before`;
}

export function Reminders({
  value,
  onChange,
  disabled,
}: {
  value: number[];
  onChange: (value: number[]) => void;
  disabled?: boolean;
}) {
  // Keep values set through the API visible even if they are not presets.
  const options = [...new Set([...PRESETS, ...value])].sort((a, b) => b - a);
  return (
    <fieldset disabled={disabled}>
      <legend className="mb-1 text-sm font-medium text-slate-800">Reminders</legend>
      <div className="flex flex-wrap gap-x-5 gap-y-2">
        {options.map((minutes) => (
          <label key={minutes} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={value.includes(minutes)}
              onChange={(event) =>
                onChange(
                  event.target.checked
                    ? [...value, minutes]
                    : value.filter((other) => other !== minutes),
                )
              }
            />
            {describe(minutes)}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
