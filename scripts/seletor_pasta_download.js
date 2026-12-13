// Seletor Nativo de Pasta Local para Download (macOS, JavaScript for Automation).
//
// Execução:   osascript -l JavaScript scripts/seletor_pasta_download.js
// Saída:      Caminho da pasta selecionada se confirmado; texto vazio se cancelado.

ObjC.import('Cocoa');

const app = $.NSApplication.sharedApplication;
app.setActivationPolicy($.NSApplicationActivationPolicyRegular);

function selecionarPastaDestino() {
  const panel = $.NSOpenPanel.openPanel;
  panel.canChooseFiles = false;
  panel.canChooseDirectories = true;
  panel.allowsMultipleSelection = false;
  panel.canCreateDirectories = true;
  panel.title = 'Destino do Download';
  panel.message = 'Selecione a pasta onde deseja salvar a música baixada:';
  panel.prompt = 'Salvar Aqui';

  // Abre posicionado por padrão na pasta Downloads do usuário
  const caminhoPadrao = ObjC.unwrap($.NSHomeDirectory()) + '/Downloads';
  panel.directoryURL = $.NSURL.fileURLWithPath(caminhoPadrao);

  // Força o seletor a ficar no topo absoluto
  panel.level = $.NSScreenSaverWindowLevel;
  panel.hidesOnDeactivate = false;
  panel.orderFrontRegardless;

  $.NSTimer.scheduledTimerWithTimeIntervalRepeatsBlock(0.05, false, function () {
    try {
      panel.level = $.NSScreenSaverWindowLevel;
      panel.orderFrontRegardless;
      app.activateIgnoringOtherApps(true);
    } catch (err) {}
  });

  app.activateIgnoringOtherApps(true);

  const resposta = panel.runModal;
  if (resposta === $.NSModalResponseOK) {
    const url = panel.URLs.objectAtIndex(0);
    return ObjC.unwrap(url.path);
  }
  return '';
}

selecionarPastaDestino();
