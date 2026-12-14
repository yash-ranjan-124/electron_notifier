# User guide

[← Docs](README.md) · [Project page](../README.md)

**Jump to:** [Roles](#roles) · [Signing in](#signing-in) · [Admins](#for-admins) · [Organizers](#for-organizers) · [Employees](#for-employees) · [Questions](#common-questions)

## Roles

| Role | Can do |
|---|---|
| **Admin** | Everything below, plus Workday, employees, tags and settings |
| **Event manager** | Events, categories, attendance and analytics |
| **Employee** | Find events, answer, check in, choose their messages |

## Signing in

Type your organization's short name and your email, then either:

- **Sign in** with a password,
- **Email me a sign-in link** (no password needed), or
- **Use single sign-on**, if your organization set it up.

## For admins

### 1. Bring in your people

Open **Workday**, enter the five values from your [Workday administrator](workday-setup.md), and save. The first sync starts by itself.

![Workday connection screen with sync history](images/workday.png)

If a fifth or more of your people vanish from the report at once, they are kept until you confirm, in case the report is wrong.

### 2. Tidy up

- **Tags:** the same skill spelled two ways can be merged, for example "JS" into "JavaScript".
- **Employees:** search, change roles, deactivate, download or delete a person's data.

![Employee list](images/employees.png)

### 3. Settings

| Setting | Effect |
|---|---|
| Reminders | Defaults for new events |
| New-event messages per week | Extra ones appear only in the app |
| Months of history to keep | Older answers, attendance, messages and clicks are deleted |
| Single sign-on | Your OpenID Connect provider, optionally required for employees |

## For organizers

### Create and publish

1. **Events → New event.** Give a title, time, and a venue or online link.
2. Add **tags**, or press **Suggest tags**.
3. Choose **who is notified** and check the preview.
4. **Save draft**, then **Publish**.

![Event editor](images/editor.png)

Changing the time or place afterwards tells everyone who answered Going or Interested. Cancelling does too.

![Events list](images/events.png)

### Check people in

Open the event and choose **Attendance and check-in**. Show the QR code on a screen. It works from one hour before the event until one hour after. You can also tick people by hand or import a list.

![QR code and check-in code](images/attendance.png)

### Read the results

**Analytics** shows invitations, clicks, interest, attendance and unsubscribes, filtered by date, category and department, with **Download CSV**. Figures about fewer than five people are hidden.

## For employees

### Your events

**For you** lists events that suit you and says why. Open one to answer **Going**, **Interested** or not going.

![Personal event list](images/feed.png)

![An event page](images/event.png)

### Your messages

**Notifications** keeps everything you were told, even if you switched email off.

![Notification list](images/notifications.png)

### Your settings

Under **Interests and settings** you can add interests, choose email and push for each kind of message, set quiet hours, mute tags, turn on push for this device and download your data.

<img src="images/preferences.png" alt="Interests and message settings" width="700">

## Common questions

| Question | Answer |
|---|---|
| Why did I get this? | Every message says why, for example "Matches your profile: Python" |
| How do I stop emails? | The link at the bottom of any email, or your settings |
| Push does nothing | Browsers block it in private windows. On iPhone or iPad, add the site to the home screen first |
| I did not get a reminder | Reminders go only to people who answered Going or Interested |
| Can my manager see what I clicked? | Analytics shows totals only, and hides small groups. Attendance lists show who came |
