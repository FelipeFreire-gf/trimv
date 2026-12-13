# TrimV

Reprodutor e cortador de vídeos para Windows, **sem perda de qualidade**.

- **Editor de cortes**: tela de exibição, botão Play que reproduz o vídeo **já editado**
  (pula os trechos removidos) e timeline com forma de onda do áudio, divisão, remoção,
  marcas de início/fim, desfazer/refazer e zoom.
- **Exportação com garantia de qualidade**: escolha entre cópia direta (bit a bit, sem
  recodificar), sem perdas (lossless), máxima, alta, equilibrada ou personalizada. Resolução,
  fps, 8/10 bits, HDR, taxa de amostragem e canais de áudio são preservados. No fim, o
  arquivo gerado é analisado e comparado com o original, item por item.
- **Reprodutor de vídeo** (menu *Modo → Reprodutor*): tela cheia, velocidade, quadro a
  quadro, faixas de áudio, retomada de onde parou, próxima/anterior da pasta e atalhos
  parecidos com os do PotPlayer.
- **Legendas**: embutidas (SRT, ASS/SSA com estilo, PGS, VobSub...) e externas. Um `.srt` com
  o mesmo nome do vídeo carrega sozinho. Dá para arrastar a legenda para a janela, ajustar
  a sincronia, o tamanho e a posição.
- Abre praticamente qualquer formato: MP4, MKV, AVI, MOV, WMV, FLV, WebM, TS/M2TS, MPG,
  VOB, 3GP, RMVB, OGV e outros.

## Download

Baixe o pacote pronto na página de [Releases](https://github.com/FelipeFreire-gf/trimv/releases):

- **Windows**: `TrimV-<versão>-windows-x64.zip`. Extraia e execute `TrimV.exe`. Não precisa instalar nada.
- **Linux (x64)**: `TrimV-<versão>-linux-x64.tar.gz`. Precisa da libmpv do sistema
  (`sudo apt install libmpv2`, `sudo dnf install mpv-libs` ou `sudo pacman -S mpv`). Extraia, execute
  `TrimV/TrimV` e, se quiser, `TrimV/install.sh` para adicioná-lo ao menu de aplicativos.

## Rodar a partir do código-fonte

Requer Python 3.10+.

- **Windows**: `run.bat`. Ele cria o ambiente virtual, instala as dependências, baixa o FFmpeg e a
  libmpv para `bin\` e abre o programa.
- **Linux**: instale a libmpv (acima) e rode `./run.sh`.

## Gerar os pacotes

```sh
pip install -r requirements.txt -r requirements-build.txt
python build.py --selftest      # gera dist/TrimV-<versão>-<sistema>-x64.(zip|tar.gz)
```

Para publicar uma versão, envie uma tag (`git tag v1.0.0 && git push origin v1.0.0`). O GitHub
Actions gera e testa os pacotes de Windows e Linux e cria a release com os dois.

## Como cortar

1. Abra o vídeo (Ctrl+O ou arraste para a janela).
2. Posicione a agulha e pressione **S** para dividir (ou dê duplo clique na timeline).
3. Clique no trecho indesejado e pressione **Delete**. Outra opção é marcar **I** (início) e
   **O** (fim) e usar *Remover seleção* ou *Manter só seleção*.
4. Pressione **Espaço** para assistir ao resultado editado.
5. Clique em **Exportar vídeo...** e escolha a qualidade.

### Qual qualidade escolher?

| Opção | Qualidade | Velocidade | Observação |
|---|---|---|---|
| Original (cópia direta) | idêntica (bit a bit) | segundos | o início de cada trecho cai no keyframe anterior |
| Sem perdas | idêntica | lenta | arquivos muito grandes |
| Máxima | visualmente idêntica | média | corte exato no quadro |
| Alta / Equilibrada | ótima / boa | média | arquivos menores |

Atalhos: menu **Ajuda → Atalhos de teclado** (F1).
