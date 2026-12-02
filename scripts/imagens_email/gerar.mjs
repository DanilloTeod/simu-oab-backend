// Gera as imagens dos emails (app/static/email/) a partir dos HTML desta pasta.
// Uso, só no computador de desenvolvimento (precisa do Playwright para Node):
//     node scripts/imagens_email/gerar.mjs
import { chromium } from 'playwright';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const pasta = path.dirname(fileURLToPath(import.meta.url));
const destino = path.resolve(pasta, '../../app/static/email');

// html -> [imagem, largura, altura, fundo transparente?]
const imagens = {
    'logo.html': ['logo.png', 64, 64, true],
    'agradecimento.html': ['agradecimento.jpg', 600, 300, false],
};

const navegador = await chromium.launch();
for (const [html, [saida, width, height, transparente]] of Object.entries(imagens)) {
    // Escala 2: nítida em telas de alta densidade, exibida na metade do tamanho.
    const pagina = await navegador.newPage({ viewport: { width, height }, deviceScaleFactor: 2 });
    await pagina.goto(pathToFileURL(path.join(pasta, html)).href);
    const jpeg = saida.endsWith('.jpg');
    await pagina.screenshot({
        path: path.join(destino, saida),
        ...(jpeg ? { type: 'jpeg', quality: 86 } : { omitBackground: transparente }),
    });
    await pagina.close();
}
await navegador.close();
