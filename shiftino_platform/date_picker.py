"""Browser date picker with a Saturday-first Gregorian week."""

DATE_PICKER = """
<style>
input.shiftino-date::-webkit-calendar-picker-indicator { display: none }
.date-picker-field { display: flex; align-items: end; gap: 4px; min-width: 0 }
.date-picker-field label { min-width: 0 }
.date-picker-field input { min-width: 0; width: 100% }
.date-picker-field .date-picker-trigger, #shiftino-calendar button {
    font: inherit; cursor: pointer; color: var(--ink); background: var(--surface);
    border: 1px solid var(--line); border-radius: 8px; min-height: 40px;
}
.date-picker-field .date-picker-trigger { padding: 0 8px }
#shiftino-calendar, #shiftino-calendar * { box-sizing: border-box }
#shiftino-calendar {
    width: min(340px, calc(100% - 24px)); border: 1px solid var(--line);
    border-radius: 14px; padding: 16px; color: var(--ink); direction: ltr;
    background: var(--surface); box-shadow: 0 12px 36px var(--dialog-shadow);
}
#shiftino-calendar::backdrop { background: var(--dialog-backdrop) }
.calendar-header, .calendar-footer {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
}
.calendar-header button, .calendar-footer button { padding: 0 10px }
.calendar-grid {
    display: grid; grid-template-columns: repeat(7, minmax(0, 1fr));
    gap: 3px; margin: 12px 0; text-align: center;
}
.calendar-grid span { font-size: 12px; color: var(--muted) }
#shiftino-calendar .calendar-grid button { padding: 0; border-color: transparent }
#shiftino-calendar button:hover:not(:disabled):not([aria-pressed="true"]) { background: var(--accent-tint) }
#shiftino-calendar button:focus-visible, .date-picker-trigger:focus-visible {
    outline: 2px solid var(--focus); outline-offset: 2px;
}
#shiftino-calendar button[aria-pressed="true"] { background: var(--primary); color: var(--primary-foreground) }
#shiftino-calendar button[aria-current="date"]:not([aria-pressed="true"]) { border-color: var(--focus) }
#shiftino-calendar button:disabled { opacity: .45; cursor: default }
#shiftino-calendar .outside:not([aria-pressed="true"]) { color: var(--muted) }
</style>
<dialog id="shiftino-calendar" aria-labelledby="calendar-month">
  <div class="calendar-header">
    <button type="button" data-action="previous" aria-label="Previous month">‹</button>
    <strong id="calendar-month" aria-live="polite"></strong>
    <button type="button" data-action="next" aria-label="Next month">›</button>
  </div>
  <div class="calendar-grid"></div>
  <div class="calendar-footer">
    <button type="button" data-action="clear">Clear</button>
    <button type="button" data-action="today">Today</button>
    <button type="button" data-action="close">Close</button>
  </div>
</dialog>
<script>
(() => {
    const dialog = document.querySelector('#shiftino-calendar');
    if (typeof dialog.showModal !== 'function') return;
    const grid = dialog.querySelector('.calendar-grid');
    const heading = dialog.querySelector('#calendar-month');
    const todayButton = dialog.querySelector('[data-action="today"]');
    const clearButton = dialog.querySelector('[data-action="clear"]');
    const monthFormat = new Intl.DateTimeFormat('en-GB', {
        month: 'long', year: 'numeric', timeZone: 'UTC'
    });
    const dateFormat = new Intl.DateTimeFormat('en-GB', { dateStyle: 'full', timeZone: 'UTC' });
    const tehranDate = new Intl.DateTimeFormat('en-CA', {
        year: 'numeric', month: '2-digit', day: '2-digit', timeZone: 'Asia/Tehran'
    });
    let field, trigger, month, today;

    function dateValue(date) {
        return date.toISOString().slice(0, 10);
    }

    function allowed(value) {
        return (!field.min || value >= field.min) && (!field.max || value <= field.max);
    }

    function select(value) {
        field.value = value;
        field.dispatchEvent(new Event('input', { bubbles: true }));
        field.dispatchEvent(new Event('change', { bubbles: true }));
        dialog.close();
    }

    function render() {
        heading.textContent = monthFormat.format(month);
        grid.replaceChildren();
        for (const weekday of ['Sa', 'Su', 'Mo', 'Tu', 'We', 'Th', 'Fr']) {
            const label = document.createElement('span');
            label.textContent = weekday;
            grid.append(label);
        }
        const day = new Date(month);
        day.setUTCDate(1 - (month.getUTCDay() + 1) % 7);
        for (let index = 0; index < 42; index++, day.setUTCDate(day.getUTCDate() + 1)) {
            const value = dateValue(day);
            const button = document.createElement('button');
            button.type = 'button';
            button.textContent = day.getUTCDate();
            button.dataset.date = value;
            button.tabIndex = -1;
            button.disabled = !allowed(value);
            button.classList.toggle('outside', day.getUTCMonth() !== month.getUTCMonth());
            button.setAttribute('aria-label', dateFormat.format(day));
            button.setAttribute('aria-pressed', value === field.value);
            if (value === today) button.setAttribute('aria-current', 'date');
            grid.append(button);
        }
        const first = grid.querySelector('[aria-pressed="true"]:not(:disabled)')
            || grid.querySelector('[aria-current="date"]:not(:disabled)')
            || grid.querySelector('button:not(:disabled)');
        if (first) first.tabIndex = 0;
        todayButton.disabled = !allowed(today);
        clearButton.disabled = !field.value;
    }

    dialog.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button) return;
        if (button.dataset.date) select(button.dataset.date);
        if (button.dataset.action === 'clear') select('');
        if (button.dataset.action === 'today') select(today);
        if (button.dataset.action === 'close') dialog.close();
        if (['previous', 'next'].includes(button.dataset.action)) {
            month.setUTCMonth(month.getUTCMonth() + (button.dataset.action === 'next' ? 1 : -1));
            render();
        }
    });
    dialog.addEventListener('keydown', event => {
        const offsets = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
        const offset = offsets[event.key];
        if (!offset || !event.target.dataset.date) return;
        event.preventDefault();
        const date = new Date(event.target.dataset.date + 'T00:00:00Z');
        date.setUTCDate(date.getUTCDate() + offset);
        const value = dateValue(date);
        if (!allowed(value)) return;
        if (date.getUTCMonth() !== month.getUTCMonth() || date.getUTCFullYear() !== month.getUTCFullYear()) {
            date.setUTCDate(1);
            month = date;
            render();
        }
        const next = grid.querySelector('[data-date="' + value + '"]');
        if (next) {
            grid.querySelector('[tabindex="0"]').tabIndex = -1;
            next.tabIndex = 0;
            next.focus();
        }
    });
    dialog.addEventListener('close', () => trigger?.focus());

    for (const input of document.querySelectorAll('input[type="date"]')) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'date-picker-trigger';
        button.textContent = 'Calendar';
        button.setAttribute('aria-haspopup', 'dialog');
        button.setAttribute('aria-controls', dialog.id);
        const label = input.labels?.[0];
        if (label) button.setAttribute('aria-label', 'Open calendar: ' + label.textContent.trim());
        const target = label?.contains(input) ? label : input;
        const wrapper = document.createElement('div');
        wrapper.className = 'date-picker-field';
        target.before(wrapper);
        wrapper.append(target, button);
        input.classList.add('shiftino-date');
        function open() {
            if (dialog.open || input.disabled || input.readOnly) return;
            field = input;
            trigger = button;
            const parts = Object.fromEntries(tehranDate.formatToParts().map(part => [part.type, part.value]));
            today = parts.year + '-' + parts.month + '-' + parts.day;
            month = new Date((field.value || today).slice(0, 7) + '-01T00:00:00Z');
            render();
            dialog.showModal();
            grid.querySelector('[tabindex="0"]')?.focus();
        }
        button.addEventListener('click', open);
        input.addEventListener('keydown', event => {
            if ((event.altKey && event.key === 'ArrowDown') || event.key === 'F4') {
                event.preventDefault();
                open();
            }
        });
    }
})();
</script>
"""
