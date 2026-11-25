// The glue between display.js and the Calendars section (calendar_feeds.js), so display.js only has thin hook calls.
//
// createCalendarHook({ctx, getDraft, getSaved, isSaving, edit}) -> the feeds section plus:
//   guardSave()        true when Save may go on; otherwise it has toasted the reason and moved focus
//   saveError(err)     true when err was a calendar answer and has been toasted (display.js skips its own toast)
// edit(mutate) is display.js applying a mutation to the draft and repainting.
import { createFeedsSection } from './calendar_feeds.js';

export function createCalendarHook({ ctx, getDraft, getSaved, isSaving, edit }) {
  const view = createFeedsSection({
    ctx,
    getDraft,
    getSaved,
    commit: (mutate) => { if (!isSaving()) edit(mutate); },   // the form is locked while a Save is in flight
    isSaving,
    isActive: () => Boolean(getDraft()) && getDraft().mode === 'calendar',
  });
  const visible = () => getDraft().mode === 'calendar';
  return Object.assign(view, {
    panelFields({ selectField, checkField }, options) {       // the fields above the feed list, then the list itself
      return [
        selectField('calendar.view', 'View', options.view, 'Day shows today as a timeline; Week shows the seven days of this week; Month shows the whole month.'),
        selectField('calendar.time_format', 'Time format', options.time_format),
        checkField('calendar.show_seconds', 'Show seconds'),
        selectField('calendar.first_day', 'Week starts on', options.first_day, 'Used by the Month and Week views.'),
        checkField('calendar.week_numbers', 'Show week numbers', 'Month and Week views. Week numbers are shown when the week starts on Monday.'),
        checkField('calendar.mark_alarm_days', 'Mark days that have an alarm', 'Month and Week views.'),
        view.el,
      ];
    },
    guardSave() {
      if (view.validate()) return true;           // the calendars are checked here first; the server still decides
      ctx.toast(visible() ? 'Not saved. Fix the calendar settings first.' : 'Not saved. The calendar settings need fixing: choose Calendar mode to see them.', 'error');
      if (visible()) view.focusProblem();
      return false;
    },
    saveError(err) {
      const text = view.handleSaveError(err);
      if (text) ctx.toast(text, 'error');
      return Boolean(text);
    },
  });
}
