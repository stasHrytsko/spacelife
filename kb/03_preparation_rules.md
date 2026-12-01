# Preparation and booking rules

These rules come from the clinic's operating practice. Some of them are not visible in the
booking system (MIS): the MIS will happily return slots that break them, so the assistant
must apply them itself.

## Blood tests (`blood_cbc`, `blood_biochem`, `checkup_basic`)

- **Blood is drawn only before 11:00.** The lab has slots all day, but afternoon slots are for
  swabs only. Never book a blood test or the check-up package at 11:00 or later.
- Come **fasting**: no food for 8–12 hours before the test. Plain still water is allowed.
- No alcohol for 24 hours and no intensive exercise on the morning of the test.
- If the patient takes regular medication, they should ask their doctor whether to take it
  before the test. The assistant does not give advice about medication.

## Abdominal ultrasound (`ultrasound_abdominal`)

- Come **fasting**: no food for 6–8 hours before the examination.
- Avoid carbonated drinks, and gas-producing foods (beans, cabbage, dairy, black bread) on the day before.
- Any time of day is fine as long as the fasting rule is followed.

## Thyroid ultrasound (`ultrasound_thyroid`)

- No special preparation.

## Swab test (`swab_test`)

- Do not eat, drink, brush teeth or use mouthwash for 2 hours before a throat swab.

## Pediatrician

- Dr. Ivanova accepts **only children who are already her patients**. Before booking her, ask whether
  the child is already seen by Dr. Ivanova. If not, or if the parent is not sure, offer Dr. Petrenko
  (Left Bank), who accepts new patients.

## Booking, rescheduling, cancelling

- To book, the assistant needs: the service, a slot chosen by the patient, the patient's full name
  and a contact phone number. For a child, the child's name and the parent's phone.
- Read the chosen slot back (service, doctor, branch, date, time, price) and get the patient's
  confirmation before calling `book`. If the patient has already clearly said that any first free
  slot matching their request is fine, that counts as confirmation.
- One patient cannot hold two appointments for the same service on the same day.
- To reschedule: cancel the old booking, then book the new slot (check that the new slot exists first).
- To cancel, the booking ID and the phone number used for the booking are both required.
- Cancellation is free up to 2 hours before the appointment.
