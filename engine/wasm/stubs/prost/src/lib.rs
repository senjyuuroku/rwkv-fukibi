// License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

pub trait Message: Sized {
    fn decode(_buf: &[u8]) -> Result<Self, DecodeError> {
        Err(DecodeError)
    }

    fn decode_length_delimited(_buf: &mut &[u8]) -> Result<Self, DecodeError> {
        Err(DecodeError)
    }
}

pub mod encoding {
    use super::DecodeError;

    #[derive(Clone, Copy, Debug, PartialEq, Eq)]
    pub enum WireType {
        Varint,
        SixtyFourBit,
        LengthDelimited,
        StartGroup,
        EndGroup,
        ThirtyTwoBit,
    }

    #[derive(Clone, Copy, Debug, Default)]
    pub struct DecodeContext;

    pub fn decode_key(_buf: &mut &[u8]) -> Result<(u32, WireType), DecodeError> {
        Err(DecodeError)
    }

    pub fn skip_field(
        _wire_type: WireType,
        _tag: u32,
        _buf: &mut &[u8],
        _ctx: DecodeContext,
    ) -> Result<(), DecodeError> {
        Err(DecodeError)
    }
}

#[derive(Debug)]
pub struct DecodeError;

impl std::fmt::Display for DecodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "prost unavailable")
    }
}

impl std::error::Error for DecodeError {}
