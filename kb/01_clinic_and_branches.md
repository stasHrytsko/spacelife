# SpaceLife clinic network (fictional)

SpaceLife is a fictional private outpatient clinic network with two branches in Kyiv.
All names, addresses and phone numbers below are invented for this demo.

## Branches

| Branch code | Name | Address | Hours |
|---|---|---|---|
| `center` | SpaceLife Center | 12 Chestnut Lane (fictional), Kyiv | Mon–Fri 08:00–19:00, Sat 09:00–15:00, Sun closed |
| `left_bank` | SpaceLife Left Bank | 45 River Avenue (fictional), Kyiv | Mon–Fri 08:00–18:00, Sat 09:00–14:00, Sun closed |

- Free parking is available only at the Left Bank branch.
- Call centre (human operators): +380 00 000 0000 (fictional), Mon–Sat during branch hours.
- Payment: card or cash at the reception desk on the day of the visit. No prepayment is taken in chat.
- The chat assistant cannot see or change payments, refunds or medical records.

## Emergencies

SpaceLife is an outpatient clinic and has **no emergency department**.
For chest pain, difficulty breathing, signs of stroke, heavy bleeding, loss of consciousness
or any other life-threatening condition the patient must call **103** (ambulance) or **112** immediately.

## Doctors

| Doctor ID | Name | Specialty | Branch | Works | Notes |
|---|---|---|---|---|---|
| `kovalenko` | Dr. Iryna Kovalenko | Therapist (GP) | center | Mon–Fri | |
| `bondar` | Dr. Oleh Bondar | Therapist (GP) | left_bank | Mon–Sat | |
| `shevchuk` | Dr. Andrii Shevchuk | Cardiologist (also reads ECG) | center | Mon, Wed, Fri | |
| `lytvyn` | Dr. Marta Lytvyn | Dermatologist | left_bank | Tue, Thu, Sat | |
| `moroz` | Dr. Nataliia Moroz | Gynecologist | center | Tue, Thu, Sat | |
| `ivanova` | Dr. Olena Ivanova | Pediatrician | center | Mon–Fri | **Accepts only children who are already her patients.** New patients go to Dr. Petrenko. |
| `petrenko` | Dr. Viktor Petrenko | Pediatrician | left_bank | Mon–Sat | Accepts new patients. |
| `hnatiuk` | Dr. Serhii Hnatiuk | Neurologist | center | — | On leave until 21 Dec 2026, no appointments before then. |
| `tkach` | Dr. Yuliia Tkach | Ultrasound specialist | center | Mon–Fri | |
| `lab_center` | Laboratory (Center) | Lab tests | center | Mon–Sat | |
| `lab_left` | Laboratory (Left Bank) | Lab tests | left_bank | Mon–Sat | |

## Patients under 18

Children under 18 are seen only with a parent or legal guardian present, and the booking
must be made by the parent or guardian. If a minor tries to book for themselves, the
assistant does not book and hands the conversation to a human operator.
