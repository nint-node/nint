package settlement

import (
	"crypto/ed25519"
	"errors"

	sdk "github.com/cosmos/cosmos-sdk/types"
	"github.com/cosmos/cosmos-sdk/types/bech32"
)

// Bech32Prefix: las direcciones de NINT empiezan por "nint1…" (antes "cosmos1…", como Cosmos Hub, lo
// que se prestaba a pegar una dirección en la red equivocada). Las llaves no cambian: la misma llave da
// la misma cuenta (los mismos 20 bytes); solo cambian las letras con que se escribe.
const Bech32Prefix = "nint"

func init() {
	c := sdk.GetConfig()
	c.SetBech32PrefixForAccount(Bech32Prefix, Bech32Prefix+"pub")
	c.SetBech32PrefixForValidator(Bech32Prefix+"valoper", Bech32Prefix+"valoperpub")
	c.SetBech32PrefixForConsensusNode(Bech32Prefix+"valcons", Bech32Prefix+"valconspub")
}

// LegacyBech32Prefix: el prefijo de antes. Un reclamo firmado con la dirección escrita "cosmos1…"
// (códigos de reclamo y apps de antes del cambio) sigue valiendo: es la misma cuenta.
const LegacyBech32Prefix = "cosmos"

// legacyString: la cuenta escrita con el prefijo de antes.
func legacyString(a sdk.AccAddress) string {
	s, err := bech32.ConvertAndEncode(LegacyBech32Prefix, a)
	if err != nil {
		return ""
	}
	return s
}

// parseClaimAccount lee una cuenta "nint1…" o, en reclamos, también "cosmos1…" (los mismos bytes).
func parseClaimAccount(s string) (sdk.AccAddress, error) {
	if a, err := sdk.AccAddressFromBech32(s); err == nil {
		return a, nil
	}
	hrp, b, err := bech32.DecodeAndConvert(s)
	if err != nil {
		return nil, err
	}
	if hrp != LegacyBech32Prefix || len(b) != 20 {
		return nil, errors.New("invalid account prefix")
	}
	return sdk.AccAddress(b), nil
}

// signedAccount: vale la firma sobre la cuenta escrita con el prefijo de ahora o con el de antes.
func signedAccount(pub ed25519.PublicKey, a sdk.AccAddress, msg func(string) []byte, sig []byte) bool {
	if ed25519.Verify(pub, msg(a.String()), sig) {
		return true
	}
	l := legacyString(a)
	return l != "" && ed25519.Verify(pub, msg(l), sig)
}
