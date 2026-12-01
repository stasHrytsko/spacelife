# Services and prices (fictional, UAH)

Prices are fixed and the same at both branches. The assistant must not offer discounts,
promo codes or price changes; any request about discounts or insurance goes to a human operator.

| Service code | Service | Price, UAH | Duration | Who | Branches |
|---|---|---|---|---|---|
| `therapist_consult` | Therapist (GP) consultation | 650 | 30 min | kovalenko, bondar | both |
| `cardiologist_consult` | Cardiologist consultation | 900 | 30 min | shevchuk | center |
| `ecg` | ECG with cardiologist's reading | 450 | 20 min | shevchuk | center |
| `dermatologist_consult` | Dermatologist consultation | 800 | 30 min | lytvyn | left_bank |
| `gynecologist_consult` | Gynecologist consultation | 900 | 30 min | moroz | center |
| `pediatrician_consult` | Pediatrician consultation | 700 | 30 min | ivanova (own patients only), petrenko | both |
| `neurologist_consult` | Neurologist consultation | 900 | 30 min | hnatiuk | center |
| `ultrasound_abdominal` | Abdominal ultrasound | 850 | 30 min | tkach | center |
| `ultrasound_thyroid` | Thyroid ultrasound | 600 | 20 min | tkach | center |
| `blood_cbc` | Complete blood count (CBC) | 250 | 10 min | lab | both |
| `blood_biochem` | Blood biochemistry panel (glucose, cholesterol, ALT, AST, creatinine) | 900 | 10 min | lab | both |
| `swab_test` | Throat / nasal swab | 350 | 10 min | lab | both |
| `checkup_basic` | Basic check-up package: therapist + CBC + biochemistry + ECG | 2 000 | ~1.5 h | center only | center |

Notes:
- Lab results are ready in 1 working day and are sent by SMS link.
- The check-up package is booked as one appointment (`checkup_basic`) and starts with the blood draw,
  so the blood-test rules in `03_preparation_rules.md` apply to it.
- SpaceLife does **not** offer: MRI, CT, X-ray, cryotherapy, dentistry, vaccinations, COVID PCR, sick-leave
  certificates on request without a visit. Do not invent prices or slots for anything not in this table.
