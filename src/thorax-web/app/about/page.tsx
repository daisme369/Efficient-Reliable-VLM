import { Brand } from '@/components/shell';

export const metadata = { title: 'About' };

// The NIH terms ask every use of the demo images to link the source, name the provider and cite the paper.
export default function AboutPage() {
  return <div className="login-shell">
    <header className="login-header"><Brand /><span className="app-descriptor">Chest X-ray Reading Assistant</span></header>
    <main className="login-main" id="main-content">
      <section className="about-card surface" aria-labelledby="about-heading">
        <h1 id="about-heading">About Thorax AI</h1>
        <p>An academic capstone demo: a chest X-ray reading workspace where an AI model suggests and a doctor decides. It is not a medical device and must not be used for patient care.</p>
        <h2>Demo images</h2>
        <p>The demo chest X-rays are from the NIH Chest X-ray dataset, provided by the NIH Clinical Center: <a href="https://nihcc.app.box.com/v/ChestXray-NIHCC">nihcc.app.box.com/v/ChestXray-NIHCC</a>.</p>
        <p className="citation">Xiaosong Wang, Yifan Peng, Le Lu, Zhiyong Lu, Mohammadhadi Bagheri, Ronald Summers. ChestX-ray8: Hospital-scale Chest X-ray Database and Benchmarks on Weakly-Supervised Classification and Localization of Common Thorax Diseases. IEEE CVPR, pp. 3462–3471, 2017.</p>
        <h2>AI models</h2>
        <p>M1 and B1 are our fine-tuned adapters on Google’s MedGemma 1.5 4B, used under the Health AI Developer Foundations terms of use. They were trained on MIMIC-CXR (PhysioNet, credentialed access); no MIMIC images are shown in this app.</p>
        <p><a href="/login">Back to sign in</a></p>
      </section>
    </main>
  </div>;
}
