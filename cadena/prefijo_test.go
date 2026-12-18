package settlement

import (
	"crypto/ed25519"
	"encoding/hex"
	"strings"
	"testing"

	sdk "github.com/cosmos/cosmos-sdk/types"
)

// Las direcciones salen "nint1…" y un reclamo firmado con la misma cuenta escrita "cosmos1…" (códigos
// de antes del cambio de prefijo) sigue valiendo; otra red ("osmo1…") no.
func TestPrefijoNintYReclamoLegado(t *testing.T) {
	ctx, engine, _ := testEngine(t, "nint-prefijo")
	must(t, engine.Init(ctx, Head{Height: 0, Tip: "genesis"}))
	wallet := sdk.AccAddress([]byte("wallet-prefijo-nint1"))
	if !strings.HasPrefix(wallet.String(), "nint1") {
		t.Fatalf("prefijo: %s", wallet.String())
	}
	viejo := legacyString(wallet)
	if !strings.HasPrefix(viejo, "cosmos1") {
		t.Fatalf("legado: %s", viejo)
	}
	if a, err := parseClaimAccount(viejo); err != nil || !a.Equals(wallet) {
		t.Fatalf("cosmos1 en reclamo: %v %v", a, err)
	}
	if _, err := sdk.AccAddressFromBech32(viejo); err == nil {
		t.Fatal("fuera de los reclamos, cosmos1 ya no vale")
	}
	if _, err := parseClaimAccount("osmo1" + viejo[7:]); err == nil {
		t.Fatal("otra red no vale")
	}
	nodePub, nodePriv, _ := ed25519.GenerateKey(nil)
	node := hex.EncodeToString(nodePub)
	must(t, engine.BindAuditor(ctx, wallet, node, ed25519.Sign(nodePriv, bindingMessage(ctx.ChainID(), node, viejo))))
	if !engine.rewardAccount(ctx, node).Equals(wallet) {
		t.Fatal("el reclamo firmado con cosmos1 no vinculó la cuenta")
	}
}
