// License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

pub mod deck_config {
    #[derive(Clone, Debug, Default)]
    pub struct DeckConfig {
        pub id: i64,
        pub name: String,
    }
    impl prost::Message for DeckConfig {}

    pub mod deck_config {
        pub mod config {
            #[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
            pub enum ReviewCardOrder {
                #[default]
                Day,
                DayThenDeck,
                DeckThenDay,
                IntervalsAscending,
                IntervalsDescending,
                EaseAscending,
                EaseDescending,
                RetrievabilityAscending,
                RetrievabilityDescending,
                RelativeOverdueness,
                Random,
                Added,
                ReverseAdded,
            }

            impl TryFrom<i32> for ReviewCardOrder {
                type Error = ();
                fn try_from(value: i32) -> Result<Self, ()> {
                    match value {
                        0 => Ok(Self::Day),
                        1 => Ok(Self::DayThenDeck),
                        2 => Ok(Self::DeckThenDay),
                        3 => Ok(Self::IntervalsAscending),
                        4 => Ok(Self::IntervalsDescending),
                        5 => Ok(Self::EaseAscending),
                        6 => Ok(Self::EaseDescending),
                        7 => Ok(Self::RetrievabilityAscending),
                        8 => Ok(Self::Random),
                        9 => Ok(Self::Added),
                        10 => Ok(Self::ReverseAdded),
                        11 => Ok(Self::RetrievabilityDescending),
                        12 => Ok(Self::RelativeOverdueness),
                        _ => Err(()),
                    }
                }
            }
        }
    }
}

pub mod decks {
    #[derive(Clone, Debug, Default)]
    pub struct Deck {
        pub id: i64,
        pub name: String,
    }
    impl prost::Message for Deck {}
}

pub mod scheduler {
    pub mod rwkv_historical_review_inputs_response {
        #[derive(Clone, Debug, Default)]
        pub struct Review {
            pub review_id: i64,
            pub card_id: i64,
            pub note_id: i64,
            pub deck_id: i64,
            pub preset_id: i64,
            pub ease: i64,
            pub duration_millis: i64,
            pub review_kind: i64,
            pub interval_days: i64,
            pub ease_factor: i64,
            pub card_type: i64,
            pub day_offset: i64,
            pub elapsed_days: i64,
            pub elapsed_seconds: i64,
            pub show_millis: i64,
        }
        impl prost::Message for Review {}
    }
}
