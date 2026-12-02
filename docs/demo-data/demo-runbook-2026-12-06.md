# Demo runbook, 06/12/2026

For whoever presents the live demo at https://thorax-capstone.duckdns.org. Passwords are **not** in this file; use the team's password list. Every step below has been run on the live site or by the browser tests.

## 1. The day before

- [ ] **Code:** the live site runs the latest `vietanh` commit.
  - Check the deploy log, or ask Claude to compare the server's `git log -1` with GitHub.
  - New settings in `.env` need **two** deploy runs.
- [ ] **Accounts:** sign in once with each of the four accounts (technician, admin, resident, doctor).
- [ ] **Demo state:**
  - PX-1045 (Daniel Morgan) shows the red **Urgent** marker in the doctor's worklist.
  - PX-1062 to PX-1079 (the NIH X-rays) are in the doctor's worklist and still unread.
- [ ] **Credit:** the Modal account has credit, and both models show "deployed": https://modal.com/apps/capvietanh11/main/deployed/thorax-vllm
- [ ] **Backup:** record a short screen video of sections 3 to 6, in case the network fails on the day.

## 2. Twenty minutes before

1. **Wake the models.** Open these in a browser tab and leave them loading until each one shows a page, which takes 4–14 minutes:
   - M1: https://capvietanh11--thorax-vllm-serve.us-east.modal.run/health
   - B1: https://capvietanh11--thorax-vllm-serve-b1.us-east.modal.run/health (only if you will show B1)
2. **Keep them warm.** A model switches off after 15 idle minutes. If the demo starts more than 10 minutes after warm-up, reload the `/health` tabs.
3. **Set up the browser.** Use a desktop window at least 1280 px wide, since the app asks for one. Zoom to 100%.

## 3. Technician: bring an X-ray in (about 2 min)

1. Sign in as **technician@thorax.demo**. The intake page opens.
2. Click **Register new patient** and fill in a made-up name, never a real person. Then click **Register and add study**.
3. Pick an image from `D:\thorax-demo-images` (public NIH images), tick the "synthetic or permitted" box, choose **Urgent**, then click **Upload study**.
4. **Say:** image metadata (EXIF) is stripped on upload, and no doctor is assigned yet. The screen says so.

## 4. Admin: assign and oversee (about 1 min)

1. Sign in as **admin@thorax.demo**. Assign the new patient to the doctor and the resident.
2. Show the **AI** tab. **Pause AI** stops new AI requests for everyone, while doctors can still read and sign by hand. Then click **Resume AI**.
3. Show the **Activity log**.

## 5. Resident: urgent path (about 2 min)

1. Sign in as **annotator@thorax.demo**, the resident. Open **PX-1045**, the urgent study.
2. Click **Analyze selected image**, review the findings, then go to the report.
3. Click **Release preliminary**, tick **Critical finding?**, fill in **Who was told, and how** (for example "ER doctor, phone"), and confirm.
4. **Say:** the report now carries a "PRELIMINARY: not signed by a doctor" banner. Residents cannot sign.

## 6. Doctor: the full reading (about 5 min, the core of the demo)

1. **Worklist.** Sign in as **doctor@thorax.demo**. PX-1045 is first in the list, with the red **Urgent** marker.
2. **Over-read the resident.** Open PX-1045. Choose **Minor change** (or **Agree**, or **Major change**), then click **Approve final report (Gate 2)**. The grade feeds the admin's over-read statistics.
3. **Real AI on a known case.** Open **PX-1072**, whose NIH label is pleural effusion. Click **Analyze selected image**.
4. In **Discussion**, the **Model** box at the top is set to M1. Ask *"Write the impression for this chest X-ray."* In testing, M1 answered "Large right pleural effusion with associated atelectasis".
5. Switch **Model** to **B1 (short answers)** and ask *"Is there a pleural effusion?"* Every answer is labelled with the model that gave it.
6. **Similar cases.** Open the **Similar cases** tab, search "effusion" for signed cases, then click **Compare** to see one side by side.
7. **Findings.**
   - Accept or edit each suggestion, then click **Save findings** and **Approve findings (Gate 1)**.
   - Click **Generate report**: the draft is built from the approved findings, not written by the model.
   - Click **Approve final report (Gate 2)**.

Good images, from the 1 Dec test:
- PX-1072 and PX-1077 (effusion)
- PX-1078 and PX-1079 (consolidation)
- PX-1069 (edema)

Avoid PX-1076 (pneumothorax) and PX-1065 (cardiomegaly): the model misses both.

## 7. If something goes wrong

| Problem | What to do |
|---|---|
| AI says unavailable or times out | The model is still waking. Say so and continue with findings by hand (**Start manual review**). Retry in a few minutes; the request has a **Try again** button |
| The whole site is down | Play the backup video. The server is EC2 `thorax-app` in Sydney, and Claude can check it with SSM |
| Signed out unexpectedly | Sessions end after 30 idle minutes; sign in again. Reloading a page also signs you out, so navigate by clicking |
| Upload refused: "date in the future" | Fixed on 3 Dec: the server now accepts "today" in any time zone. Before that fix, uploads made between 00:00 and 07:00 Vietnam time were refused |

## 8. Questions to expect

| Question | Short answer |
|---|---|
| How accurate is the model? | B1 scored 81.4% on closed and 56.6% on open questions on 2,414 MIMIC validation questions. M1's own validation figures are still to be loaded. Our NIH check (9 of 16 findings found on 18 images) is a sanity check, not a benchmark |
| Can the AI make a diagnosis? | No. Every answer is marked "needs doctor review"; the doctor approves the findings (Gate 1) and signs the report (Gate 2) |
| Does it look at the region I draw? | Not reliably. The region is sent, but the model mostly ignores it, as we tested. Treat the region as the doctor's own annotation |
| Why Modal, not AWS? | AWS refused our GPU quota twice. The identical model server runs on a Modal GPU, which costs nothing when idle |
| Is patient data safe? | Only public (NIH) or synthetic images are used. Names and patient codes are blocked from AI questions, the database is private and encrypted, and secrets stay in AWS Parameter Store |
| Where do the images come from? | The NIH Chest X-ray dataset (CC0); see the **About and data credits** link on the sign-in page |

## 9. After the demo

- Change all four demo passwords.
- If no more demos are planned, ask Claude to stop the Modal app and decide which AWS resources to keep.
